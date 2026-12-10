"""Adapter LLM giả có độ trễ, chỉ dùng cho load test và quét bảo mật (`LLM_PROVIDER=fake`).

Khác `FakeLLM` (hàng đợi kịch bản, dành cho test): lớp này không giữ hàng đợi hay trạng thái, mỗi
lời gọi chỉ `await asyncio.sleep(độ trễ)` rồi trả đầu ra dựng từ mẫu cố định theo tên `output_type`.
Nhờ vậy nhiều phiên chạy song song dùng chung một thực thể an toàn.

Cấm dùng ở production: `Settings` và `llm_factory` đều chặn. Không log nội dung lời gọi.
"""

import asyncio
import copy
from collections.abc import Sequence

from pydantic import BaseModel, ValidationError

from src.adapters.latency_fake_templates import FIXED_TEXT, TEMPLATES
from src.core.errors import LLMOutputError
from src.ports.llm import (
    LLMMessage,
    LLMRole,
    LLMStructuredResult,
    LLMTextResult,
    LLMUsage,
    validate_messages,
)

_CHARS_PER_TOKEN = 4


class LatencyFakeLLM:
    """LLM giả: ngủ `latency_ms` mili giây rồi trả đầu ra mẫu hợp lệ theo schema yêu cầu."""

    def __init__(self, *, latency_ms: int = 800, model_id: str = "latency-fake-llm-v1") -> None:
        self._latency_s = max(0, latency_ms) / 1000
        self._model_id = model_id

    @property
    def provider(self) -> str:
        """Tên provider."""
        return "fake"

    @property
    def model_id(self) -> str:
        """Mã model giả ghi vào báo cáo."""
        return self._model_id

    async def generate_text(
        self,
        *,
        role: LLMRole,
        system: str,
        messages: Sequence[LLMMessage],
        max_output_tokens: int | None = None,
    ) -> LLMTextResult:
        """Trả một chuỗi cố định sau độ trễ."""
        validate_messages(messages)
        await asyncio.sleep(self._latency_s)
        return LLMTextResult(
            text=FIXED_TEXT,
            model_id=self._model_id,
            usage=self._usage(system, messages, FIXED_TEXT),
        )

    async def generate_structured[T: BaseModel](
        self,
        *,
        role: LLMRole,
        system: str,
        messages: Sequence[LLMMessage],
        output_type: type[T],
        max_output_tokens: int | None = None,
    ) -> LLMStructuredResult[T]:
        """Trả instance của `output_type` dựng từ mẫu cùng tên sau độ trễ."""
        validate_messages(messages)
        template = TEMPLATES.get(output_type.__name__)
        if template is None:
            raise LLMOutputError(
                f"LLM giả không có đầu ra mẫu cho schema {output_type.__name__}.",
                code="fake_template_missing",
            )
        await asyncio.sleep(self._latency_s)
        try:
            parsed = output_type.model_validate(copy.deepcopy(template))
        except ValidationError as exc:
            raise LLMOutputError(
                f"Đầu ra mẫu của LLM giả không khớp schema {output_type.__name__}.",
                code="fake_template_invalid",
            ) from exc
        return LLMStructuredResult(
            parsed=parsed,
            model_id=self._model_id,
            usage=self._usage(system, messages, parsed.model_dump_json()),
        )

    @staticmethod
    def _usage(system: str, messages: Sequence[LLMMessage], output: str) -> LLMUsage:
        """Số token tất định: độ dài ký tự chia 4 (giống `FakeLLM`)."""
        input_chars = len(system) + sum(len(message.content) for message in messages)
        return LLMUsage(
            input_tokens=input_chars // _CHARS_PER_TOKEN,
            output_tokens=len(output) // _CHARS_PER_TOKEN,
            cached_input_tokens=0,
        )
