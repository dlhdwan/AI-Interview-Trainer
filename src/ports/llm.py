"""Port LLM: hợp đồng chung cho mọi adapter gọi mô hình ngôn ngữ.

Hợp đồng cho mọi adapter:
- `messages` không rỗng và kết thúc bằng lượt `user` (gọi `validate_messages` trước khi gọi API).
- `generate_structured` luôn trả instance đã validate của `output_type`.
- Lỗi provider hoặc timeout raise `ExternalProviderError`; đầu ra không khớp schema (sau khi đã
  thử lại) raise `LLMOutputError`.
- Không log `system`, `messages` hay đầu ra; chỉ log tên lời gọi, model và số token.
- Chọn model theo `role` là việc của adapter (đọc từ `src/core/config.py`).

File này không import `src.schemas.*`.
"""

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Literal, Protocol

from pydantic import BaseModel, ConfigDict, Field

LLMRole = Literal["planner", "interviewer", "judge", "extractor"]


class LLMMessage(BaseModel):
    """Một lượt hội thoại gửi cho LLM (lời nhắc hệ thống truyền riêng qua `system`)."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    role: Literal["user", "assistant"]
    content: str = Field(min_length=1)


@dataclass(frozen=True)
class LLMUsage:
    """Số token của một lời gọi (khớp trường log `cached_tokens`)."""

    input_tokens: int
    output_tokens: int
    cached_input_tokens: int = 0


@dataclass(frozen=True)
class LLMTextResult:
    """Kết quả sinh văn bản."""

    text: str
    model_id: str
    usage: LLMUsage


@dataclass(frozen=True)
class LLMStructuredResult[T: BaseModel]:
    """Kết quả sinh đầu ra có cấu trúc, đã validate theo `output_type`."""

    parsed: T
    model_id: str
    usage: LLMUsage


class LLMClient(Protocol):
    """Gọi LLM sinh văn bản hoặc đầu ra có cấu trúc (bất đồng bộ)."""

    @property
    def provider(self) -> str:
        """Tên provider (ví dụ `gemini`, `fake`)."""
        ...

    async def generate_text(
        self,
        *,
        role: LLMRole,
        system: str,
        messages: Sequence[LLMMessage],
        max_output_tokens: int | None = None,
    ) -> LLMTextResult:
        """Sinh văn bản tự do."""
        ...

    async def generate_structured[T: BaseModel](
        self,
        *,
        role: LLMRole,
        system: str,
        messages: Sequence[LLMMessage],
        output_type: type[T],
        max_output_tokens: int | None = None,
    ) -> LLMStructuredResult[T]:
        """Sinh đầu ra khớp schema `output_type`."""
        ...


def validate_messages(messages: Sequence[LLMMessage]) -> None:
    """Báo lỗi nếu `messages` rỗng hoặc không kết thúc bằng lượt `user`."""
    if not messages:
        raise ValueError("Danh sách messages không được rỗng.")
    if messages[-1].role != "user":
        raise ValueError("Phần tử cuối của messages phải là lượt 'user'.")
