"""Adapter LLM giả lập cho test và chạy cục bộ: trả đầu ra theo kịch bản xếp sẵn.

Thuần async, không ngủ, không gọi mạng, không log nội dung. Ghi lại mọi lời gọi qua `calls`
để test kiểm prompt (ví dụ test rò rỉ rubric của Agent 2).
"""

from collections import deque
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any, Literal

from pydantic import BaseModel, ValidationError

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


@dataclass(frozen=True)
class FakeLLMCall:
    """Bản ghi một lời gọi tới FakeLLM."""

    kind: Literal["text", "structured"]
    role: LLMRole
    system: str
    messages: tuple[LLMMessage, ...]
    output_type: type[BaseModel] | None


class FakeLLM:
    """LLM giả: mỗi loại đầu ra có một hàng đợi FIFO riêng (theo `output_type` với structured)."""

    def __init__(
        self,
        *,
        text_responses: Sequence[str | Exception] = (),
        structured_responses: (
            Mapping[type[BaseModel], Sequence[BaseModel | dict[str, Any] | Exception]] | None
        ) = None,
        model_id: str = "fake-llm-v1",
    ) -> None:
        self._text_queue: deque[str | Exception] = deque(text_responses)
        self._structured_queues: dict[
            type[BaseModel], deque[BaseModel | dict[str, Any] | Exception]
        ] = {
            output_type: deque(items) for output_type, items in (structured_responses or {}).items()
        }
        self._model_id = model_id
        self._calls: list[FakeLLMCall] = []

    @property
    def provider(self) -> str:
        """Tên provider."""
        return "fake"

    @property
    def calls(self) -> list[FakeLLMCall]:
        """Bản sao danh sách lời gọi theo thứ tự."""
        return list(self._calls)

    async def generate_text(
        self,
        *,
        role: LLMRole,
        system: str,
        messages: Sequence[LLMMessage],
        max_output_tokens: int | None = None,
    ) -> LLMTextResult:
        """Trả văn bản kế tiếp trong hàng đợi, hoặc raise ngoại lệ đã xếp."""
        validate_messages(messages)
        self._calls.append(FakeLLMCall("text", role, system, tuple(messages), None))
        if not self._text_queue:
            raise RuntimeError("FakeLLM hết kịch bản văn bản (lỗi của test).")
        item = self._text_queue.popleft()
        if isinstance(item, Exception):
            raise item
        usage = self._usage(system, messages, item)
        return LLMTextResult(text=item, model_id=self._model_id, usage=usage)

    async def generate_structured[T: BaseModel](
        self,
        *,
        role: LLMRole,
        system: str,
        messages: Sequence[LLMMessage],
        output_type: type[T],
        max_output_tokens: int | None = None,
    ) -> LLMStructuredResult[T]:
        """Trả đối tượng kế tiếp của hàng đợi `output_type` (đã validate, bản sao sâu)."""
        validate_messages(messages)
        self._calls.append(FakeLLMCall("structured", role, system, tuple(messages), output_type))
        queue = self._structured_queues.get(output_type)
        if not queue:
            raise RuntimeError(f"FakeLLM hết kịch bản cho {output_type.__name__} (lỗi của test).")
        item = queue.popleft()
        if isinstance(item, Exception):
            raise item
        parsed = self._to_instance(item, output_type)
        usage = self._usage(system, messages, parsed.model_dump_json())
        return LLMStructuredResult(parsed=parsed, model_id=self._model_id, usage=usage)

    @staticmethod
    def _to_instance[T: BaseModel](item: BaseModel | dict[str, Any], output_type: type[T]) -> T:
        """Chuyển phần tử kịch bản thành instance của `output_type`."""
        if isinstance(item, dict):
            try:
                return output_type.model_validate(item)
            except ValidationError as exc:
                raise LLMOutputError(
                    f"Đầu ra giả lập không khớp schema {output_type.__name__}."
                ) from exc
        if not isinstance(item, output_type):
            raise TypeError(
                f"Kịch bản FakeLLM sai kiểu: cần {output_type.__name__}, có {type(item).__name__}."
            )
        return item.model_copy(deep=True)

    @staticmethod
    def _usage(system: str, messages: Sequence[LLMMessage], output: str) -> LLMUsage:
        """Số token tất định: độ dài ký tự chia 4."""
        input_chars = len(system) + sum(len(message.content) for message in messages)
        return LLMUsage(
            input_tokens=input_chars // _CHARS_PER_TOKEN,
            output_tokens=len(output) // _CHARS_PER_TOKEN,
            cached_input_tokens=0,
        )
