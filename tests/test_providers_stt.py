"""Unit tests cho cổng STT (`src.ports.stt`), `GroqSpeechToText` và `FakeSpeechToText`."""

import asyncio
import builtins
import json
import logging
import socket
import tempfile
from collections.abc import Sequence
from types import SimpleNamespace
from typing import Any

import pytest

from src.adapters.fake_stt import FakeSpeechToText
from src.adapters.groq_stt import GroqSpeechToText
from src.core.config import Settings
from src.core.errors import ConfigurationError, ExternalProviderError, InputValidationError
from src.core.logging import SafeJsonFormatter
from src.intake.glossary import estimate_whisper_tokens
from src.ports.stt import AudioFormat, SttResult, SttSegment, sniff_audio_format, validate_audio


@pytest.fixture(autouse=True)
def _block_external_sockets(monkeypatch: pytest.MonkeyPatch) -> None:
    """Chặn mở socket ra ngoài loopback (giữ loopback cho asyncio socketpair trên Windows)."""
    original_connect = socket.socket.connect

    def _guarded_connect(sock: socket.socket, address: Any) -> Any:
        host = address[0] if isinstance(address, tuple) and address else None
        if host in ("127.0.0.1", "::1"):
            return original_connect(sock, address)
        raise AssertionError("Không được mở kết nối mạng trong unit test.")

    monkeypatch.setattr(socket.socket, "connect", _guarded_connect)


def _audio_bytes(fmt: AudioFormat | str, *, total_len: int = 2048) -> bytes:
    """Tạo payload audio giả trong RAM với đúng magic bytes theo định dạng."""
    headers: dict[str, bytes] = {
        "webm": b"\x1a\x45\xdf\xa3" + b"\x00" * 16,
        "ogg": b"OggS" + b"\x00" * 16,
        "mp4": b"\x00\x00\x00\x18ftypisom",
        "wav": b"RIFF\x24\x08\x00\x00WAVEfmt ",
        "mp3_id3": b"ID3\x03\x00\x00\x00\x00\x00\x00",
        "mp3_sync": b"\xff\xfb\x90\x00\x00\x00\x00\x00",
        "flac": b"fLaC\x00\x00\x00\x22",
    }
    header = headers[fmt]
    if total_len <= len(header):
        return header[:total_len]
    return header + b"\x01" * (total_len - len(header))


def _make_settings(**overrides: Any) -> Settings:
    """Tạo Settings độc lập không đọc .env với cấu hình giả cho Groq STT."""
    defaults: dict[str, Any] = {
        "_env_file": None,
        "stt_provider": "groq",
        "stt_api_key": "test-groq-key",
        "stt_model": "whisper-large-v3",
        "stt_min_audio_bytes": 1024,
        "stt_max_audio_bytes": 10 * 1024 * 1024,
        "stt_min_duration_seconds": 1.0,
        "stt_max_duration_seconds": 150.0,
        "stt_prompt_max_tokens": 224,
    }
    defaults.update(overrides)
    return Settings(**defaults)


class _FlexSegment(dict[str, Any]):
    """Dict cho phép truy cập khóa như thuộc tính để tương thích mọi cách đọc verbose_json."""

    def __getattr__(self, item: str) -> Any:
        try:
            return self[item]
        except KeyError as exc:
            raise AttributeError(item) from exc


class _FakeTranscriptions:
    """Mô phỏng `client.audio.transcriptions` của SDK Groq."""

    def __init__(self, responses: Sequence[Any]) -> None:
        self._queue: list[Any] = list(responses)
        self.calls: list[dict[str, Any]] = []

    async def create(self, **kwargs: Any) -> Any:
        """Ghi lại kwargs gọi SDK và trả phản hồi hoặc raise lỗi kế tiếp."""
        self.calls.append(kwargs)
        if not self._queue:
            raise RuntimeError("Hết kịch bản phản hồi giả cho Groq STT.")
        item = self._queue.pop(0)
        if isinstance(item, BaseException):
            raise item
        return item


class _FakeGroqSdk:
    """Client AsyncGroq giả tiêm qua tham số `client=`."""

    def __init__(self, responses: Sequence[Any]) -> None:
        self.transcriptions = _FakeTranscriptions(responses)
        self.audio = SimpleNamespace(transcriptions=self.transcriptions)


def _make_groq_response(
    *,
    text: str = "  Em dùng PyTorch và LoRA để fine-tune mô hình.  ",
    language: str | None = "vi",
    duration: float | None = 4.5,
    segments: Sequence[dict[str, Any]] | None = None,
) -> SimpleNamespace:
    """Tạo phản hồi giả tương ứng định dạng `verbose_json` của Groq Whisper."""
    seg_list = [
        _FlexSegment(seg)
        for seg in (
            segments
            if segments is not None
            else [
                {"start": 0.0, "end": 2.2, "text": "Em dùng PyTorch và LoRA"},
                {"start": 2.2, "end": 4.5, "text": "để fine-tune mô hình."},
            ]
        )
    ]
    return SimpleNamespace(
        text=text,
        language=language,
        duration=duration,
        segments=seg_list,
    )


def _make_groq_error(kind: str, canary: str) -> Exception:
    """Dựng lỗi SDK Groq giả với body chứa canary để kiểm tra che lỗi."""
    groq = pytest.importorskip("groq")
    httpx = pytest.importorskip("httpx")
    request = httpx.Request("POST", "https://api.groq.test/openai/v1/audio/transcriptions")

    if kind == "timeout":
        return groq.APITimeoutError(request=request)

    status_map: dict[str, tuple[type[Any], int]] = {
        "rate_limit": (groq.RateLimitError, 429),
        "auth": (groq.AuthenticationError, 401),
        "permission": (groq.PermissionDeniedError, 403),
        "bad_request": (groq.BadRequestError, 400),
        "server": (groq.InternalServerError, 500),
    }
    err_cls, status_code = status_map[kind]
    response = httpx.Response(
        status_code=status_code,
        json={"error": {"message": canary}},
        request=request,
    )
    return err_cls(message=canary, response=response, body={"error": canary})


@pytest.mark.parametrize(
    ("sample_key", "expected_format"),
    [
        ("webm", "webm"),
        ("ogg", "ogg"),
        ("mp4", "mp4"),
        ("wav", "wav"),
        ("mp3_id3", "mp3"),
        ("mp3_sync", "mp3"),
        ("flac", "flac"),
    ],
)
def test_sniff_audio_format_recognizes_supported_headers(
    sample_key: str,
    expected_format: AudioFormat,
) -> None:
    """Nhận diện đúng 6 định dạng audio qua magic bytes header."""
    payload = _audio_bytes(sample_key, total_len=32)
    assert sniff_audio_format(payload) == expected_format


@pytest.mark.parametrize(
    "bad_bytes",
    [
        b"hello",
        b"",
        b"RIFF\x00\x00\x00\x00AVI ",
    ],
)
def test_sniff_audio_format_returns_none_for_invalid_bytes(bad_bytes: bytes) -> None:
    """Trả về None khi header không khớp định dạng audio được hỗ trợ."""
    assert sniff_audio_format(bad_bytes) is None


def test_validate_audio_checks_size_and_format() -> None:
    """validate_audio kiểm tra min_bytes, max_bytes và magic bytes với đúng error code."""
    with pytest.raises(InputValidationError) as empty_exc:
        validate_audio(b"", min_bytes=16, max_bytes=1024)
    assert empty_exc.value.code == "audio_too_small"

    with pytest.raises(InputValidationError) as small_exc:
        validate_audio(_audio_bytes("webm", total_len=12), min_bytes=16, max_bytes=1024)
    assert small_exc.value.code == "audio_too_small"

    with pytest.raises(InputValidationError) as large_exc:
        validate_audio(_audio_bytes("webm", total_len=2048), min_bytes=16, max_bytes=1024)
    assert large_exc.value.code == "audio_too_large"

    with pytest.raises(InputValidationError) as fmt_exc:
        validate_audio(b"not-audio-bytes-at-all-1234", min_bytes=16, max_bytes=1024)
    assert fmt_exc.value.code == "audio_unsupported_format"

    detected = validate_audio(_audio_bytes("wav", total_len=64), min_bytes=16, max_bytes=1024)
    assert detected == "wav"


def test_groq_stt_requires_api_key_and_hides_key() -> None:
    """Thiếu stt_api_key báo ConfigurationError; có key thì repr không lộ key."""
    with pytest.raises(ConfigurationError):
        GroqSpeechToText(_make_settings(stt_api_key=None), client=_FakeGroqSdk([]))

    canary_key = "test-groq-secret-canary"
    stt = GroqSpeechToText(_make_settings(stt_api_key=canary_key), client=_FakeGroqSdk([]))
    assert stt.provider == "groq"
    assert canary_key not in repr(stt)
    assert canary_key not in str(stt)
    for attr_val in vars(stt).values():
        assert canary_key not in repr(attr_val)


def test_groq_stt_transcribe_success_in_memory_and_kwargs(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Groq transcribe xử lý audio thuần trong RAM, gửi đúng kwargs và map SttResult."""

    def _forbid_io(*args: Any, **kwargs: Any) -> Any:
        raise AssertionError("Không được ghi hoặc mở file trên đĩa khi transcribe audio.")

    monkeypatch.setattr(builtins, "open", _forbid_io)
    monkeypatch.setattr(tempfile, "NamedTemporaryFile", _forbid_io)
    monkeypatch.setattr(tempfile, "mkstemp", _forbid_io)

    audio = _audio_bytes("webm", total_len=2048)
    sdk = _FakeGroqSdk([_make_groq_response(language="en", duration=3.5)])
    stt = GroqSpeechToText(_make_settings(), client=sdk)

    result = asyncio.run(stt.transcribe(audio, language="en", prompt="PyTorch, LoRA"))

    assert len(sdk.transcriptions.calls) == 1
    sent = sdk.transcriptions.calls[0]
    assert sent["model"] == "whisper-large-v3"
    assert sent["language"] == "en"
    assert sent["prompt"] == "PyTorch, LoRA"
    assert sent["response_format"] == "verbose_json"
    assert sent["file"] == ("answer.webm", audio)

    assert isinstance(result, SttResult)
    assert result.text == "Em dùng PyTorch và LoRA để fine-tune mô hình."
    assert result.language == "en"
    assert result.duration_s == 3.5
    assert result.model_id == "whisper-large-v3"
    assert len(result.segments) == 2
    assert isinstance(result.segments[0], SttSegment)
    assert result.segments[0].start_s == 0.0
    assert result.segments[0].end_s == 2.2
    assert result.segments[0].text == "Em dùng PyTorch và LoRA"


def test_groq_stt_trims_overlong_prompt_within_limit() -> None:
    """Prompt glossary quá dài được cắt vừa stt_prompt_max_tokens mà không cắt giữa thuật ngữ."""
    terms = [f"TermAlpha{idx:03d}" for idx in range(300)]
    long_prompt = ", ".join(terms)
    sdk = _FakeGroqSdk([_make_groq_response()])
    stt = GroqSpeechToText(_make_settings(stt_prompt_max_tokens=224), client=sdk)

    asyncio.run(stt.transcribe(_audio_bytes("ogg"), language="vi", prompt=long_prompt))

    sent_prompt = sdk.transcriptions.calls[0]["prompt"]
    assert isinstance(sent_prompt, str)
    assert estimate_whisper_tokens(sent_prompt) <= 224
    kept_terms = [item.strip() for item in sent_prompt.split(",") if item.strip()]
    assert len(kept_terms) > 0
    assert all(item in terms for item in kept_terms)


def test_groq_stt_rejects_oversized_audio_before_sdk_call() -> None:
    """Audio vượt stt_max_audio_bytes raise InputValidationError trước khi gọi SDK."""
    sdk = _FakeGroqSdk([_make_groq_response()])
    stt = GroqSpeechToText(
        _make_settings(stt_min_audio_bytes=1024, stt_max_audio_bytes=10_240),
        client=sdk,
    )
    oversized = _audio_bytes("mp4", total_len=10_241)

    with pytest.raises(InputValidationError) as exc_info:
        asyncio.run(stt.transcribe(oversized, language="vi"))

    assert exc_info.value.code == "audio_too_large"
    assert sdk.transcriptions.calls == []


@pytest.mark.parametrize(
    ("response_kwargs", "expected_code"),
    [
        ({"duration": 0.4}, "audio_too_short"),
        ({"duration": 200.0}, "audio_too_long"),
        ({"text": "   \n\t "}, "audio_no_speech"),
    ],
)
def test_groq_stt_rejects_short_long_and_empty_speech(
    response_kwargs: dict[str, Any],
    expected_code: str,
) -> None:
    """Từ chối audio quá ngắn, quá dài hoặc không có lời nói với đúng mã lỗi."""
    sdk = _FakeGroqSdk([_make_groq_response(**response_kwargs)])
    stt = GroqSpeechToText(_make_settings(), client=sdk)

    with pytest.raises(InputValidationError) as exc_info:
        asyncio.run(stt.transcribe(_audio_bytes("wav"), language="vi"))

    assert exc_info.value.code == expected_code


@pytest.mark.parametrize(
    ("error_kind", "expected_code"),
    [
        ("timeout", "stt_timeout"),
        ("rate_limit", "stt_rate_limited"),
        ("auth", "stt_auth_error"),
        ("permission", "stt_auth_error"),
        ("bad_request", "stt_bad_request"),
        ("server", "stt_provider_error"),
    ],
)
def test_groq_stt_maps_sdk_errors_without_cause_or_leak(
    error_kind: str,
    expected_code: str,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Map lỗi SDK Groq sang ExternalProviderError không giữ __cause__ và không lộ canary."""
    canary = "CANARY_GROQ_ERR_BODY_77"
    sdk_err = _make_groq_error(error_kind, canary)
    sdk = _FakeGroqSdk([sdk_err])
    stt = GroqSpeechToText(_make_settings(), client=sdk)

    with caplog.at_level(logging.DEBUG), pytest.raises(ExternalProviderError) as exc_info:
        asyncio.run(stt.transcribe(_audio_bytes("flac"), language="vi"))

    exc = exc_info.value
    assert exc.code == expected_code
    assert exc.__cause__ is None
    assert exc.__suppress_context__ is True
    assert canary not in str(exc)

    formatter = SafeJsonFormatter()
    for record in caplog.records:
        assert canary not in record.getMessage()
        assert canary not in formatter.format(record)


def test_groq_stt_logs_metadata_only(caplog: pytest.LogCaptureFixture) -> None:
    """Log STT chỉ ghi model, latency_ms; tuyệt đối không ghi transcript, prompt hay API key."""
    prompt_canary = "CANARY_STT_PROMPT_ABC"
    text_canary = "CANARY_STT_TRANSCRIPT_XYZ"
    key_canary = "test-groq-key-canary-555"
    sdk = _FakeGroqSdk([_make_groq_response(text=text_canary)])
    stt = GroqSpeechToText(_make_settings(stt_api_key=key_canary), client=sdk)

    with caplog.at_level(logging.INFO):
        asyncio.run(stt.transcribe(_audio_bytes("mp3_id3"), language="vi", prompt=prompt_canary))

    formatter = SafeJsonFormatter()
    formatted_records = [json.loads(formatter.format(record)) for record in caplog.records]
    stt_calls = [item for item in formatted_records if item.get("event") == "stt_call"]
    assert len(stt_calls) == 1
    assert stt_calls[0]["model"] == "whisper-large-v3"
    assert isinstance(stt_calls[0]["latency_ms"], int | float)

    for record, formatted in zip(caplog.records, formatted_records, strict=True):
        raw_text = f"{record.getMessage()} {record.__dict__}"
        json_text = json.dumps(formatted, ensure_ascii=False)
        for canary in (prompt_canary, text_canary, key_canary):
            assert canary not in raw_text
            assert canary not in json_text


def test_fake_stt_behavior_and_calls_without_bytes() -> None:
    """FakeSpeechToText trả kịch bản theo thứ tự, ghi calls không lưu bytes và validate audio."""
    preset_result = SttResult(
        text="Kết quả đặt sẵn",
        language="en",
        duration_s=5.0,
        segments=(SttSegment(start_s=0.0, end_s=5.0, text="Kết quả đặt sẵn"),),
        model_id="fake-stt-v1",
    )
    fake_stt = FakeSpeechToText(
        responses=[
            preset_result,
            "Trả lời thứ hai",
            InputValidationError("không có tiếng", code="audio_no_speech"),
        ]
    )
    assert fake_stt.provider == "fake"

    audio1 = _audio_bytes("webm", total_len=64)
    audio2 = _audio_bytes("wav", total_len=96)
    res1 = asyncio.run(fake_stt.transcribe(audio1, language="en", prompt="PyTorch"))
    res2 = asyncio.run(fake_stt.transcribe(audio2, language="vi", prompt="LoRA"))

    assert res1 == preset_result
    assert res2.text == "Trả lời thứ hai"
    assert res2.language == "vi"
    assert res2.model_id == "fake-stt-v1"

    with pytest.raises(InputValidationError) as err_exc:
        asyncio.run(fake_stt.transcribe(audio1, language="vi"))
    assert err_exc.value.code == "audio_no_speech"

    with pytest.raises(RuntimeError):
        asyncio.run(fake_stt.transcribe(audio1, language="vi"))

    with pytest.raises(InputValidationError) as bad_fmt:
        asyncio.run(fake_stt.transcribe(b"invalid-audio-bytes", language="vi"))
    assert bad_fmt.value.code == "audio_unsupported_format"

    assert len(fake_stt.calls) == 3
    assert fake_stt.calls[0].language == "en"
    assert fake_stt.calls[0].prompt == "PyTorch"
    assert fake_stt.calls[0].audio_len == len(audio1)
    assert fake_stt.calls[1].audio_len == len(audio2)
    for call in fake_stt.calls:
        assert not any(isinstance(val, (bytes, bytearray)) for val in vars(call).values())
