"""Integration tests thủ công gọi API Gemini và Groq thật (mặc định bị bỏ qua)."""

import asyncio
import importlib
import os
from pathlib import Path

import pytest

from src.adapters.gemini_llm import GeminiLLMClient
from src.adapters.groq_stt import GroqSpeechToText
from src.agent2_interviewer.schemas import ForcedQuestion, InterviewerDecision
from src.core.config import Settings
from src.ports.llm import LLMMessage

pytestmark = pytest.mark.integration


def _require_gemini_settings() -> Settings:
    """Đọc cấu hình Gemini từ môi trường/.env; bỏ qua test nếu thiếu SDK hoặc khóa."""
    pytest.importorskip("google.genai")
    settings = Settings()
    if settings.llm_provider != "gemini" or settings.llm_api_key is None:
        pytest.skip("Cần LLM_PROVIDER=gemini và LLM_API_KEY trong môi trường/.env.")
    if not settings.agent1_model or not settings.agent2_model:
        pytest.skip("Cần AGENT1_MODEL và AGENT2_MODEL trong môi trường/.env.")
    return settings


def test_integration_gemini_generate_text() -> None:
    """Gọi Gemini thật sinh một câu ngắn và kiểm tra trả text kèm số token > 0."""
    settings = _require_gemini_settings()
    client = GeminiLLMClient(settings)
    result = asyncio.run(
        client.generate_text(
            role="planner",
            system="Trả lời đúng một câu tiếng Việt thật ngắn gọn.",
            messages=[LLMMessage(role="user", content="Chào bạn, hãy nói một câu xác nhận.")],
            max_output_tokens=64,
        )
    )

    assert result.text.strip() != ""
    assert result.usage.input_tokens > 0
    assert result.usage.output_tokens > 0


@pytest.mark.parametrize(
    ("schema_kind", "prompt_text"),
    [
        (
            "interviewer_decision",
            "Ứng viên vừa trả lời rất ngắn về RAG, hãy đánh giá sơ bộ và hỏi thêm.",
        ),
        (
            "forced_question",
            "Viết đúng một câu hỏi ngắn bằng tiếng Việt về đánh giá mô hình ML.",
        ),
        (
            "cv_extraction",
            "Trích dự án và kỹ năng từ văn bản giả: Dự án chatbot RAG dùng PyTorch, FAISS.",
        ),
    ],
)
def test_integration_gemini_generate_structured_schemas(
    schema_kind: str,
    prompt_text: str,
) -> None:
    """Kiểm tra tính tương thích schema Pydantic công khai khi gửi tới Gemini thật."""
    settings = _require_gemini_settings()
    if schema_kind == "interviewer_decision":
        output_type: type = InterviewerDecision
    elif schema_kind == "forced_question":
        output_type = ForcedQuestion
    else:
        cv_mod = importlib.import_module("src.intake.cv_extractor")
        output_type = cv_mod.CvExtraction

    client = GeminiLLMClient(settings)
    result = asyncio.run(
        client.generate_structured(
            role="planner",
            system="Trả về đúng JSON hợp lệ theo schema được yêu cầu.",
            messages=[LLMMessage(role="user", content=prompt_text)],
            output_type=output_type,
            max_output_tokens=512,
        )
    )

    assert isinstance(result.parsed, output_type)
    assert result.usage.input_tokens > 0


def test_integration_groq_stt_sample_audio() -> None:
    """Gọi Groq Whisper thật khi có cấu hình và biến môi trường STT_SAMPLE_AUDIO."""
    pytest.importorskip("groq")
    sample_path_str = os.environ.get("STT_SAMPLE_AUDIO", "").strip()
    if not sample_path_str:
        pytest.skip("Chưa đặt STT_SAMPLE_AUDIO trỏ tới file audio giả.")
    sample_path = Path(sample_path_str)
    if not sample_path.is_file():
        pytest.skip("File STT_SAMPLE_AUDIO không tồn tại.")

    settings = Settings()
    if settings.stt_provider != "groq" or settings.stt_api_key is None:
        pytest.skip("Cần STT_PROVIDER=groq và STT_API_KEY trong môi trường/.env.")

    stt = GroqSpeechToText(settings)
    result = asyncio.run(
        stt.transcribe(
            sample_path.read_bytes(),
            language="vi",
            prompt="PyTorch, RAG, LoRA",
        )
    )
    assert result.text.strip() != ""
