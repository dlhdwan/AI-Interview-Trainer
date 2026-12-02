"""Unit tests cho `src.intake.glossary` và `src.intake.voice`."""

import ast
import asyncio
import builtins
import inspect
import socket
import tempfile
from typing import Any

import pytest
from tests.test_audio_wav import make_wav_bytes

from src.adapters.fake_stt import FakeSpeechToText
from src.core.config import PROJECT_ROOT, Settings
from src.core.errors import InputValidationError
from src.intake.glossary import build_stt_glossary, estimate_whisper_tokens, trim_glossary
from src.intake.voice import RedactedTranscription, SegmentTiming, transcribe_answer
from src.ports.stt import SttResult, SttSegment
from src.schemas.public import CandidateInput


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


def _valid_webm_audio(size: int = 128) -> bytes:
    """Tạo payload audio WebM giả hợp lệ trong RAM."""
    header = b"\x1a\x45\xdf\xa3"
    return header + b"\x00" * max(0, size - len(header))


def _make_candidate(**overrides: Any) -> CandidateInput:
    """Tạo CandidateInput giả đủ độ dài hợp lệ cho bài test glossary."""
    defaults: dict[str, Any] = {
        "jd_text": "Tuyển kỹ sư AI làm việc với hệ thống thực tế có quy mô lớn tại sản phẩm.",
        "project_pitch": "Em xây dựng hệ thống tìm kiếm tài liệu thông minh hỗ trợ hỏi đáp.",
        "skills": [],
        "cv_projects": [],
        "technical_language": "vi",
    }
    defaults.update(overrides)
    return CandidateInput(**defaults)


def test_build_stt_glossary_priority_order_and_dedup() -> None:
    """Glossary ưu tiên skills -> Pitch -> cv_projects -> JD và khử trùng không phân biệt hoa."""
    candidate = _make_candidate(
        skills=["PyTorch", "LoRA"],
        project_pitch=(
            "Em xây dựng hệ thống chatbot dùng RAG và FAISS với độ trễ thấp trong thực tế."
        ),
        cv_projects=["API phục vụ mô hình viết bằng FastAPI cùng thư viện pytorch."],
        jd_text=("Ứng viên cần thành thạo Docker, Kubernetes, PyTorch và triển khai hệ thống ML."),
    )

    glossary = build_stt_glossary(candidate, max_tokens=224)
    assert glossary == "PyTorch, LoRA, RAG, FAISS, FastAPI, Docker, Kubernetes"


def test_build_stt_glossary_skips_redacted_placeholders_and_empty_candidate() -> None:
    """Bỏ qua skill chỉ chứa nhãn ẩn PII như [SCHOOL] và trả chuỗi rỗng khi không có thuật ngữ."""
    candidate_with_placeholders = _make_candidate(
        skills=["[SCHOOL]", "Ngành [NAME]", "PyTorch"],
    )
    assert build_stt_glossary(candidate_with_placeholders, max_tokens=224) == "PyTorch"

    empty_candidate = _make_candidate(
        jd_text="Tuyển thực tập sinh nghiên cứu dữ liệu văn bản tiếng Việt trong bốn tháng.",
        project_pitch="Em đã hoàn thành đề tài tốt nghiệp về phân tích dữ liệu bán hàng tuần.",
        skills=[],
        cv_projects=[],
    )
    assert build_stt_glossary(empty_candidate, max_tokens=224) == ""


def test_trim_glossary_and_build_glossary_respect_max_tokens_without_splitting() -> None:
    """Cắt glossary vừa giới hạn token ước lượng mà không cắt dở giữa thuật ngữ."""
    raw_terms = [f"TechStack{idx:03d}" for idx in range(120)]
    joined = ", ".join(raw_terms)

    trimmed = trim_glossary(joined, max_tokens=40)
    assert trimmed != ""
    assert estimate_whisper_tokens(trimmed) <= 40
    parts = [item.strip() for item in trimmed.split(",") if item.strip()]
    assert all(item in raw_terms for item in parts)
    assert parts == raw_terms[: len(parts)]

    candidate = _make_candidate(skills=raw_terms[:30])
    built = build_stt_glossary(candidate, max_tokens=25)
    assert estimate_whisper_tokens(built) <= 25
    built_parts = [item.strip() for item in built.split(",") if item.strip()]
    assert built_parts == raw_terms[: len(built_parts)]


def test_glossary_module_does_not_import_sealed_or_rubric() -> None:
    """Kiểm tra tĩnh AST: glossary không import vùng sealed/rubric và chỉ nhận CandidateInput."""
    glossary_path = PROJECT_ROOT / "src" / "intake" / "glossary.py"
    tree = ast.parse(glossary_path.read_text(encoding="utf-8"))

    forbidden_tokens = ("sealed", "rubric", "must_have_keys", "agent1_evaluator", "worker")
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                lowered = alias.name.lower()
                assert not any(tok in lowered for tok in forbidden_tokens)
        elif isinstance(node, ast.ImportFrom):
            module_name = (node.module or "").lower()
            assert not any(tok in module_name for tok in forbidden_tokens)
            for alias in node.names:
                lowered = alias.name.lower()
                assert not any(tok in lowered for tok in forbidden_tokens)

    sig = inspect.signature(build_stt_glossary)
    assert list(sig.parameters) == ["candidate", "max_tokens"]


def test_transcribe_answer_redacts_pii_and_drops_segment_text() -> None:
    """transcribe_answer ẩn PII trên văn bản và chỉ giữ timing + word_count ở từng đoạn."""
    fake_result = SttResult(
        text="Em là Nguyễn Văn An, email an@x.com, em dùng LoRA",
        language="vi",
        duration_s=6.5,
        segments=(
            SttSegment(start_s=0.0, end_s=3.0, text="Em là Nguyễn Văn An,"),
            SttSegment(start_s=3.0, end_s=6.5, text="email an@x.com, em dùng LoRA"),
        ),
        model_id="fake-stt-v1",
    )
    stt = FakeSpeechToText([fake_result])
    settings = Settings(_env_file=None)

    output = asyncio.run(
        transcribe_answer(
            stt,
            make_wav_bytes(duration_s=2.0),
            language="vi",
            glossary="LoRA, PyTorch",
            settings=settings,
        )
    )

    assert isinstance(output, RedactedTranscription)
    assert output.text == "Em là [NAME], email [EMAIL], em dùng LoRA"
    assert output.duration_s == 6.5
    assert output.model_id == "fake-stt-v1"
    assert output.segments == (
        SegmentTiming(start_s=0.0, end_s=3.0, word_count=5),
        SegmentTiming(start_s=3.0, end_s=6.5, word_count=5),
    )
    for seg in output.segments:
        assert not hasattr(seg, "text")
        assert "Nguyễn Văn An" not in repr(seg)
        assert "an@x.com" not in repr(seg)


def test_transcribe_answer_forwards_language_and_glossary_by_stage() -> None:
    """Chuyển đúng ngôn ngữ theo giai đoạn (en cho intro_project, vi cho technical) và glossary."""
    stt = FakeSpeechToText(
        [
            "I built a RAG pipeline using FAISS.",
            "Em dùng LoRA để giảm số tham số huấn luyện.",
        ]
    )
    settings = Settings(_env_file=None)

    intro_res = asyncio.run(
        transcribe_answer(
            stt,
            make_wav_bytes(duration_s=2.0),
            language="en",
            glossary="RAG, FAISS",
            settings=settings,
        )
    )
    tech_res = asyncio.run(
        transcribe_answer(
            stt,
            make_wav_bytes(duration_s=2.0),
            language="vi",
            glossary="LoRA, PyTorch",
            settings=settings,
        )
    )

    assert intro_res.text == "I built a RAG pipeline using FAISS."
    assert tech_res.text == "Em dùng LoRA để giảm số tham số huấn luyện."
    assert stt.calls[0].language == "en"
    assert stt.calls[0].prompt == "RAG, FAISS"
    assert stt.calls[1].language == "vi"
    assert stt.calls[1].prompt == "LoRA, PyTorch"


def test_transcribe_answer_keeps_audio_in_memory_without_disk_writes(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Xử lý audio qua transcribe_answer hoàn toàn trong RAM, không mở hay ghi file đĩa."""

    def _forbid_io(*args: Any, **kwargs: Any) -> Any:
        raise AssertionError("Không được mở hoặc ghi file đĩa khi xử lý audio.")

    monkeypatch.setattr(builtins, "open", _forbid_io)
    monkeypatch.setattr(tempfile, "NamedTemporaryFile", _forbid_io)
    monkeypatch.setattr(tempfile, "mkstemp", _forbid_io)

    stt = FakeSpeechToText(["Em tối ưu độ trễ bằng vLLM và batching."])
    result = asyncio.run(
        transcribe_answer(
            stt,
            make_wav_bytes(duration_s=2.0),
            language="vi",
            glossary=None,
            settings=Settings(_env_file=None),
        )
    )
    assert result.text == "Em tối ưu độ trễ bằng vLLM và batching."


def test_transcribe_answer_propagates_stt_errors_and_enforces_answer_max_chars() -> None:
    """Lan truyền lỗi từ STT và chặn transcript vượt quá `answer_max_chars`."""
    stt = FakeSpeechToText(
        [
            InputValidationError("Không nhận diện được lời nói.", code="audio_no_speech"),
            "a " * 2500,
        ]
    )
    settings = Settings(_env_file=None, answer_max_chars=4000)

    with pytest.raises(InputValidationError) as stt_exc:
        asyncio.run(
            transcribe_answer(
                stt,
                make_wav_bytes(duration_s=2.0),
                language="vi",
                glossary=None,
                settings=settings,
            )
        )
    assert stt_exc.value.code == "audio_no_speech"

    with pytest.raises(InputValidationError):
        asyncio.run(
            transcribe_answer(
                stt,
                make_wav_bytes(duration_s=2.0),
                language="vi",
                glossary=None,
                settings=settings,
            )
        )


def test_transcribe_answer_rejects_webm_and_short_wav_without_calling_stt() -> None:
    """transcribe_answer từ chối WebM hoặc WAV quá ngắn ngay trong RAM, không gọi FakeSTT."""
    settings = Settings(_env_file=None)
    for bad_audio in (_valid_webm_audio(2048), make_wav_bytes(duration_s=0.3)):
        stt = FakeSpeechToText(["Không được phép gọi."])
        with pytest.raises(InputValidationError):
            asyncio.run(
                transcribe_answer(
                    stt,
                    bad_audio,
                    language="vi",
                    glossary=None,
                    settings=settings,
                )
            )
        assert len(stt.calls) == 0
