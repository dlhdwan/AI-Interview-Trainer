"""Unit tests kiểm tra phân tích header WAV PCM16 mono và giới hạn chi phí STT."""

from __future__ import annotations

import asyncio
import struct
from typing import Any

import pytest

from src.adapters.fake_stt import FakeSpeechToText
from src.core.config import Settings
from src.core.errors import InputValidationError
from src.intake.voice import transcribe_answer, wav_duration_seconds


def make_wav_bytes(
    *,
    duration_s: float = 2.0,
    sample_rate: int = 16_000,
    channels: int = 1,
    bits_per_sample: int = 16,
    audio_format: int = 1,
    extra_chunk: tuple[bytes, bytes] | None = None,
    claimed_data_bytes: int | None = None,
) -> bytes:
    """Tạo dữ liệu WAV RIFF trong RAM để kiểm tra parse header và tính thời lượng."""
    bytes_per_sample = max(1, bits_per_sample // 8)
    block_align = channels * bytes_per_sample
    byte_rate = sample_rate * block_align
    actual_data_bytes = int(round(sample_rate * block_align * duration_s))
    header_data_size = claimed_data_bytes if claimed_data_bytes is not None else actual_data_bytes

    fmt_payload = struct.pack(
        "<HHIIHH",
        audio_format,
        channels,
        sample_rate,
        byte_rate,
        block_align,
        bits_per_sample,
    )
    fmt_chunk = b"fmt " + struct.pack("<I", len(fmt_payload)) + fmt_payload

    extra_bytes = b""
    if extra_chunk is not None:
        fourcc, payload = extra_chunk
        padding = b"\x00" if len(payload) % 2 == 1 else b""
        extra_bytes = fourcc + struct.pack("<I", len(payload)) + payload + padding

    data_chunk = b"data" + struct.pack("<I", header_data_size) + (b"\x00" * actual_data_bytes)
    body = b"WAVE" + fmt_chunk + extra_bytes + data_chunk
    return b"RIFF" + struct.pack("<I", len(body)) + body


def test_wav_pcm16_mono_valid_durations_rates_and_extra_chunks() -> None:
    """WAV PCM16 mono hợp lệ ở các tần số chuẩn và biên thời lượng đi qua STT; lệch biên bị chặn."""
    settings = Settings(
        _env_file=None,
        stt_min_duration_seconds=2.0,
        stt_max_duration_seconds=10.0,
    )
    valid_cases = [
        make_wav_bytes(duration_s=2.0, sample_rate=8_000),
        make_wav_bytes(duration_s=2.0, sample_rate=16_000),
        make_wav_bytes(duration_s=10.0, sample_rate=16_000),
        make_wav_bytes(duration_s=2.5, sample_rate=48_000),
        make_wav_bytes(
            duration_s=2.5,
            sample_rate=16_000,
            extra_chunk=(b"JUNK", b"\x01\x02\x03"),
        ),
    ]
    for payload in valid_cases:
        stt = FakeSpeechToText(["Em tách tập train và test trước khi chuẩn hóa."])
        result = asyncio.run(
            transcribe_answer(
                stt,
                payload,
                language="vi",
                glossary=None,
                settings=settings,
            )
        )
        assert result.text == "Em tách tập train và test trước khi chuẩn hóa."
        assert len(stt.calls) == 1

    # Chệch biên thời lượng: 1.9s (< 2.0s) và 10.1s (> 10.0s) phải bị chặn trước khi gọi STT.
    for bad_duration in (1.9, 10.1):
        stt = FakeSpeechToText(["Không được phép gọi tới đây."])
        bad_wav = make_wav_bytes(duration_s=bad_duration, sample_rate=16_000)
        with pytest.raises(InputValidationError) as exc_info:
            asyncio.run(
                transcribe_answer(
                    stt,
                    bad_wav,
                    language="vi",
                    glossary=None,
                    settings=settings,
                )
            )
        assert exc_info.value.code
        assert len(stt.calls) == 0


@pytest.mark.parametrize(
    ("label", "payload"),
    [
        ("webm_container", b"\x1a\x45\xdf\xa3" + (b"\x00" * 4096)),
        ("random_bytes", b"NOT_A_WAV_PAYLOAD_" * 150),
        ("non_pcm_ieee_float", make_wav_bytes(duration_s=2.0, audio_format=3)),
        ("stereo_two_channels", make_wav_bytes(duration_s=2.0, channels=2)),
        ("bits_per_sample_8", make_wav_bytes(duration_s=2.0, bits_per_sample=8)),
        ("bits_per_sample_24", make_wav_bytes(duration_s=2.0, bits_per_sample=24)),
        ("sample_rate_too_low", make_wav_bytes(duration_s=2.0, sample_rate=4_000)),
        ("sample_rate_too_high", make_wav_bytes(duration_s=2.0, sample_rate=96_000)),
        ("truncated_header", b"RIFF\x24\x00\x00\x00WAVE" + (b"\x00" * 1024)),
        (
            "truncated_data_chunk",
            make_wav_bytes(duration_s=2.0, claimed_data_bytes=16_000 * 2 * 10),
        ),
        ("too_short_duration", make_wav_bytes(duration_s=0.5, sample_rate=16_000)),
        ("too_long_duration_under_byte_limit", make_wav_bytes(duration_s=160.0, sample_rate=8_000)),
    ],
)
def test_wav_rejects_invalid_format_header_and_non_wav_before_stt(
    label: str,
    payload: bytes,
) -> None:
    """Audio sai định dạng, sai header PCM16 mono hoặc sai thời lượng bị chặn trước STT."""
    _ = label
    settings = Settings(_env_file=None)
    stt = FakeSpeechToText(["Không được phép gọi STT."])

    with pytest.raises(InputValidationError) as exc_info:
        asyncio.run(
            transcribe_answer(
                stt,
                payload,
                language="vi",
                glossary=None,
                settings=settings,
            )
        )

    assert exc_info.value.code != ""
    assert len(stt.calls) == 0


def test_stt_cost_guard_settings_defaults() -> None:
    """Cấu hình mặc định giới hạn kích thước audio ~5MB và trần lượt/thời lượng theo phiên."""
    cfg: Any = Settings(_env_file=None)
    assert 4 * 1024 * 1024 <= cfg.stt_max_audio_bytes <= 6 * 1024 * 1024
    assert cfg.max_answer_attempts_per_session == 40
    assert cfg.stt_seconds_budget_per_session == 1200


def _wav_with_junk_chunks(*, junk_before_fmt: int, junk_before_data: int) -> bytes:
    """WAV 2 giây 16 kHz có chèn các chunk `JUNK` rỗng trước `fmt ` và trước `data`."""
    rate = 16_000
    data = b"\x00" * (rate * 2 * 2)
    fmt_payload = struct.pack("<HHIIHH", 1, 1, rate, rate * 2, 2, 16)
    junk = b"JUNK" + struct.pack("<I", 0)
    body = (
        b"WAVE"
        + junk * junk_before_fmt
        + b"fmt "
        + struct.pack("<I", len(fmt_payload))
        + fmt_payload
        + junk * junk_before_data
        + b"data"
        + struct.pack("<I", len(data))
        + data
    )
    return b"RIFF" + struct.pack("<I", len(body)) + body


def test_wav_chunk_count_limit_boundary() -> None:
    """Tổng 16 chunk (tính cả `fmt ` và `data`) vẫn hợp lệ; 17 chunk thì bị từ chối là hỏng."""
    settings = Settings(_env_file=None)
    assert wav_duration_seconds(
        _wav_with_junk_chunks(junk_before_fmt=0, junk_before_data=14), settings=settings
    ) == pytest.approx(2.0)

    with pytest.raises(InputValidationError) as exc_info:
        wav_duration_seconds(
            _wav_with_junk_chunks(junk_before_fmt=0, junk_before_data=15), settings=settings
        )
    assert exc_info.value.code == "audio_invalid"


def test_wav_many_empty_chunks_before_fmt_rejected_without_calling_stt() -> None:
    """WAV có 20 chunk `JUNK` rỗng trước `fmt ` bị chặn `audio_invalid`, STT không được gọi."""
    settings = Settings(_env_file=None)
    stt = FakeSpeechToText()
    audio = _wav_with_junk_chunks(junk_before_fmt=20, junk_before_data=0)

    with pytest.raises(InputValidationError) as exc_info:
        asyncio.run(transcribe_answer(stt, audio, language="vi", glossary=None, settings=settings))
    assert exc_info.value.code == "audio_invalid"
    assert stt.calls == []
