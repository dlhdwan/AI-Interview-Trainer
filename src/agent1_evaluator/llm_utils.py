"""Tiện ích dùng chung cho các bước gọi LLM song song của Agent 1.

- `run_limited`: chạy một lời gọi trong giới hạn đồng thời của semaphore.
- `gather_or_cancel`: chờ nhiều task, một task lỗi thì hủy các task còn lại.
- `UsageTally`: cộng dồn số lời gọi và token (không giữ nội dung).
"""

import asyncio
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass, field

from pydantic import BaseModel

from src.ports.llm import LLMStructuredResult, LLMUsage


async def run_limited[T: BaseModel](
    semaphore: asyncio.Semaphore, start_call: Callable[[], Awaitable[LLMStructuredResult[T]]]
) -> LLMStructuredResult[T]:
    """Chạy một lời gọi LLM trong giới hạn đồng thời (chỉ tạo lời gọi khi đã có chỗ)."""
    async with semaphore:
        return await start_call()


async def gather_or_cancel[T](tasks: Sequence["asyncio.Task[T]"]) -> list[T]:
    """Chờ mọi task; một task lỗi thì hủy các task còn lại và raise lỗi đó."""
    try:
        done, pending = await asyncio.wait(tasks, return_when=asyncio.FIRST_EXCEPTION)
        for task in pending:
            task.cancel()
        await asyncio.gather(*pending, return_exceptions=True)
        for task in tasks:
            if task in done:
                task.result()  # raise lỗi của task đã hỏng (theo thứ tự tạo)
        return [task.result() for task in tasks]
    finally:
        for task in tasks:
            if not task.done():
                task.cancel()


@dataclass
class UsageTally:
    """Cộng dồn số lời gọi LLM và token (không giữ nội dung)."""

    calls: int = 0
    input_tokens: int = 0
    output_tokens: int = 0
    cached_input_tokens: int = 0
    model_ids: dict[str, str] = field(default_factory=dict)

    def add(self, name: str, model_id: str, usage: LLMUsage) -> None:
        """Ghi một lời gọi tên `name`, dùng model `model_id`."""
        self.calls += 1
        self.input_tokens += usage.input_tokens
        self.output_tokens += usage.output_tokens
        self.cached_input_tokens += usage.cached_input_tokens
        self.model_ids[name] = model_id
