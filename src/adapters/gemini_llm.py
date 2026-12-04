"""Adapter LLM dùng Gemini qua SDK `google-genai` (`LLMClient` của `src/ports/llm.py`).

Phiên bản SDK đã kiểm bằng `inspect` khi viết adapter: `google-genai` 3.6.1 (kéo theo `httpx2`
2.17.0; `httpx` 0.28.1 đến từ `groq`). Đã xác nhận:
- `genai.Client(api_key=, http_options=types.HttpOptions(timeout=<mili giây>))`; trường `timeout`
  của `HttpOptions` ghi rõ đơn vị mili giây. Dựng client không gọi mạng.
- `await client.aio.models.generate_content(model=, contents=, config=)` với
  `types.GenerateContentConfig` có đủ `system_instruction`, `max_output_tokens`,
  `response_mime_type`, `response_schema` và `response_json_schema`.
- `types.Content(role=, parts=[types.Part.from_text(text=)])` (`text` là tham số từ khóa bắt buộc).
- Phản hồi: `text`, `candidates[0].finish_reason` (enum `FinishReason`: STOP, MAX_TOKENS...),
  `prompt_feedback.block_reason` (enum `BlockedReason`), `usage_metadata` với
  `prompt_token_count`, `candidates_token_count`, `cached_content_token_count`,
  `thoughts_token_count` (mọi trường có thể `None`).
- Lỗi: `errors.APIError(code, response_json, response=None)` có `.code`; `ClientError` (4xx) và
  `ServerError` (5xx). Lỗi mạng của SDK đến từ `httpx` hoặc `httpx2` (cả hai được bắt ở đây).

Structured output: gửi `response_json_schema` (JSON Schema do pydantic sinh) cùng
`response_mime_type="application/json"`, rồi luôn validate lại bằng
`output_type.model_validate_json` (không tin `response.parsed`). Adapter không giữ state hội
thoại và không cache prompt giữa các lời gọi. Không đặt `temperature` và không bật thinking
(dùng mặc định provider); `max_output_tokens` tính cả token thinking ở model có thinking nên đặt
quá thấp có thể làm JSON bị cụt (MAX_TOKENS, adapter xử lý như đầu ra lỗi và gọi lại).

Log chỉ có tên lời gọi, model, số token, độ trễ và mã lỗi; không có system, messages, đầu ra hay
thông điệp lỗi của SDK.
"""

import asyncio
import json
import random
import time
from collections.abc import Awaitable, Callable, Sequence
from typing import Any

import httpx
from google import genai
from google.genai import errors as genai_errors
from google.genai import types
from pydantic import BaseModel, ValidationError

from src.core.config import Settings
from src.core.errors import ConfigurationError, ExternalProviderError, LLMOutputError
from src.core.logging import get_logger
from src.ports.llm import (
    LLMMessage,
    LLMRole,
    LLMStructuredResult,
    LLMTextResult,
    LLMUsage,
    validate_messages,
)

logger = get_logger(__name__)

try:  # google-genai mới dùng httpx2; bắt thêm để nhận diện đúng timeout/lỗi kết nối
    import httpx2
except ImportError:  # pragma: no cover - phụ thuộc phiên bản SDK
    _TIMEOUT_ERRORS: tuple[type[BaseException], ...] = (TimeoutError, httpx.TimeoutException)
    _TRANSPORT_ERRORS: tuple[type[BaseException], ...] = (httpx.TransportError,)
else:
    _TIMEOUT_ERRORS = (TimeoutError, httpx.TimeoutException, httpx2.TimeoutException)
    _TRANSPORT_ERRORS = (httpx.TransportError, httpx2.TransportError)

# Phản hồi HTTP 200 nhưng body không phải JSON hợp lệ: SDK raise lỗi giải mã. Coi như đầu ra
# sai schema (retry rồi `LLMOutputError`), không để lỗi lan nguyên trạng.
_BAD_BODY_ERRORS: tuple[type[BaseException], ...] = tuple(
    [json.JSONDecodeError]
    + [
        error_type
        for error_type in (getattr(genai_errors, "UnknownApiResponseError", None),)
        if error_type is not None
    ]
)
_TRANSIENT_STATUS: frozenset[int] = frozenset({429, 500, 502, 503, 504})
_BLOCKED_FINISH_REASONS: frozenset[str] = frozenset(
    {
        "SAFETY",
        "RECITATION",
        "BLOCKLIST",
        "PROHIBITED_CONTENT",
        "SPII",
        "IMAGE_SAFETY",
        "IMAGE_PROHIBITED_CONTENT",
        "MODEL_ARMOR",
    }
)
_NOT_BLOCKED_REASONS: frozenset[str] = frozenset({"", "NONE", "BLOCKED_REASON_UNSPECIFIED"})
_MAX_BACKOFF_SECONDS = 8.0

_ERROR_MESSAGES: dict[str, str] = {
    "llm_timeout": "Gemini quá thời gian chờ",
    "llm_rate_limited": "Gemini đang bị giới hạn lượt gọi",
    "llm_auth_error": "Gemini từ chối khóa API",
    "llm_provider_error": "Gemini gặp lỗi",
}


def _enum_name(value: Any) -> str:
    """Tên enum của SDK (hoặc chuỗi thô trong test), viết hoa, không có tiền tố lớp."""
    if value is None:
        return ""
    name = getattr(value, "name", None)
    return str(name if name is not None else value).rsplit(".", 1)[-1].upper()


def _classify_error(error: Exception) -> tuple[str, int | None, bool] | None:
    """Phân loại lỗi SDK thành (mã lỗi, HTTP status, có thử lại được không).

    Trả về `None` nếu không phải lỗi provider (để lan ra nguyên trạng, ví dụ lỗi lập trình).
    """
    if isinstance(error, genai_errors.APIError):
        status = error.code if isinstance(error.code, int) else None
        if status == 429:
            return "llm_rate_limited", status, True
        if status in (401, 403):
            return "llm_auth_error", status, False
        return "llm_provider_error", status, status in _TRANSIENT_STATUS
    if isinstance(error, _TIMEOUT_ERRORS):
        return "llm_timeout", None, True
    if isinstance(error, _TRANSPORT_ERRORS):
        return "llm_provider_error", None, True
    return None


class GeminiLLMClient:
    """Gọi Gemini cho cả bốn vai; chọn model theo vai, không giữ state giữa các lời gọi."""

    def __init__(
        self,
        settings: Settings,
        *,
        client: Any | None = None,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
        rng: Callable[[], float] = random.random,
    ) -> None:
        if settings.llm_api_key is None:
            raise ConfigurationError("Thiếu LLM_API_KEY cho nhà cung cấp LLM 'gemini'.")
        if not settings.agent1_model or not settings.agent2_model:
            raise ConfigurationError(
                "Cần đặt AGENT1_MODEL và AGENT2_MODEL cho nhà cung cấp 'gemini'."
            )
        self._agent1_model = settings.agent1_model
        self._agent2_model = settings.agent2_model
        self._extractor_model = settings.extractor_model or settings.agent1_model
        self._max_retries = settings.llm_max_retries
        self._schema_retries = settings.llm_schema_retries
        self._sleep = sleep
        self._rng = rng
        # Khóa chỉ dùng lúc dựng client, không lưu dạng chuỗi trong adapter.
        self._client: Any = (
            client
            if client is not None
            else genai.Client(
                api_key=settings.llm_api_key.get_secret_value(),
                http_options=types.HttpOptions(timeout=int(settings.llm_timeout_seconds * 1000)),
            )
        )

    def __repr__(self) -> str:
        return f"GeminiLLMClient(agent1={self._agent1_model!r}, agent2={self._agent2_model!r})"

    @property
    def provider(self) -> str:
        """Tên provider."""
        return "gemini"

    def model_for(self, role: LLMRole) -> str:
        """Model dùng cho từng vai: planner/judge theo Agent 1, interviewer theo Agent 2."""
        if role == "interviewer":
            return self._agent2_model
        if role == "extractor":
            return self._extractor_model
        return self._agent1_model

    async def generate_text(
        self,
        *,
        role: LLMRole,
        system: str,
        messages: Sequence[LLMMessage],
        max_output_tokens: int | None = None,
    ) -> LLMTextResult:
        """Sinh văn bản tự do; văn bản rỗng được gọi lại tối đa `llm_schema_retries` lần."""
        text, usage = await self._run(
            role=role,
            kind="text",
            system=system,
            messages=messages,
            max_output_tokens=max_output_tokens,
            output_type=None,
        )
        return LLMTextResult(text=text, model_id=self.model_for(role), usage=usage)

    async def generate_structured[T: BaseModel](
        self,
        *,
        role: LLMRole,
        system: str,
        messages: Sequence[LLMMessage],
        output_type: type[T],
        max_output_tokens: int | None = None,
    ) -> LLMStructuredResult[T]:
        """Sinh đầu ra khớp `output_type`, đã validate lại bằng pydantic."""
        text, usage = await self._run(
            role=role,
            kind="structured",
            system=system,
            messages=messages,
            max_output_tokens=max_output_tokens,
            output_type=output_type,
        )
        # `_run` đã validate thành công, validate lại ở đây chỉ để lấy instance có kiểu đúng.
        parsed = output_type.model_validate_json(text)
        return LLMStructuredResult(parsed=parsed, model_id=self.model_for(role), usage=usage)

    async def _run(
        self,
        *,
        role: LLMRole,
        kind: str,
        system: str,
        messages: Sequence[LLMMessage],
        max_output_tokens: int | None,
        output_type: type[BaseModel] | None,
    ) -> tuple[str, LLMUsage]:
        """Gọi LLM kèm retry đầu ra lỗi, cộng dồn usage mọi lần thử, log kết quả."""
        validate_messages(messages)
        model = self.model_for(role)
        call_name = f"{role}.{kind}"
        contents = self._to_contents(messages)
        config = self._build_config(system, max_output_tokens, output_type)
        started = time.perf_counter()
        total = LLMUsage(0, 0, 0)
        try:
            for _attempt in range(self._schema_retries + 1):
                response = await self._call_with_retry(model, contents, config)
                if response is None:  # body không phải JSON: tính là một lần thử sai schema
                    continue
                total = _add_usage(total, _usage_of(response))
                self._raise_if_blocked(response)
                text = _usable_text(response, output_type)
                if text is not None:
                    self._log_success(call_name, model, total, started)
                    return text, total
            raise LLMOutputError(self._invalid_output_message(output_type, model)) from None
        except (ExternalProviderError, LLMOutputError) as error:
            self._log_error(call_name, model, error.code, started, error.provider_status)
            raise

    @staticmethod
    def _invalid_output_message(output_type: type[BaseModel] | None, model: str) -> str:
        if output_type is None:
            return f"Gemini ({model}) trả văn bản rỗng."
        return f"Gemini trả đầu ra không khớp schema {output_type.__name__}."

    @staticmethod
    def _to_contents(messages: Sequence[LLMMessage]) -> list[types.Content]:
        """Gộp các lượt cùng vai liên tiếp bằng dòng trống; `assistant` thành `model`."""
        merged: list[tuple[str, str]] = []
        for message in messages:
            role = "model" if message.role == "assistant" else "user"
            if merged and merged[-1][0] == role:
                merged[-1] = (role, f"{merged[-1][1]}\n\n{message.content}")
            else:
                merged.append((role, message.content))
        return [
            types.Content(role=role, parts=[types.Part.from_text(text=text)])
            for role, text in merged
        ]

    @staticmethod
    def _build_config(
        system: str,
        max_output_tokens: int | None,
        output_type: type[BaseModel] | None,
    ) -> types.GenerateContentConfig:
        """Dựng config; `system` rỗng thì không gửi `system_instruction`."""
        kwargs: dict[str, Any] = {}
        if system:
            kwargs["system_instruction"] = system
        if max_output_tokens is not None:
            kwargs["max_output_tokens"] = max_output_tokens
        if output_type is not None:
            kwargs["response_mime_type"] = "application/json"
            kwargs["response_json_schema"] = _provider_schema(output_type.model_json_schema())
        return types.GenerateContentConfig(**kwargs)

    async def _call_with_retry(
        self,
        model: str,
        contents: list[types.Content],
        config: types.GenerateContentConfig,
    ) -> Any | None:
        """Gọi SDK; lỗi tạm thời retry có backoff, lỗi khác map sang `ExternalProviderError`.

        Trả `None` khi provider trả body không giải mã được (không mang nội dung lỗi theo).
        """
        for attempt in range(self._max_retries + 1):
            try:
                return await self._client.aio.models.generate_content(
                    model=model, contents=contents, config=config
                )
            except _BAD_BODY_ERRORS:
                return None
            except Exception as error:
                classified = _classify_error(error)
                if classified is None:
                    raise
                code, status, transient = classified
                if transient and attempt < self._max_retries:
                    delay = min(_MAX_BACKOFF_SECONDS, 2.0**attempt) * (0.5 + self._rng())
                    await self._sleep(delay)
                    continue
                suffix = f", HTTP {status}" if status is not None else ""
                message = f"{_ERROR_MESSAGES[code]} (model {model}{suffix})."
                provider_error = ExternalProviderError(message, code=code)
                provider_error.provider_status = status
                raise provider_error from None
        raise AssertionError("Vòng retry kết thúc mà không trả về hay báo lỗi.")  # pragma: no cover

    @staticmethod
    def _raise_if_blocked(response: Any) -> None:
        """Phản hồi bị chặn (không có candidate, bị lọc an toàn) báo lỗi ngay, không retry."""
        feedback = getattr(response, "prompt_feedback", None)
        block_reason = _enum_name(getattr(feedback, "block_reason", None))
        candidates = getattr(response, "candidates", None)
        blocked = (
            block_reason not in _NOT_BLOCKED_REASONS
            or not candidates
            or _enum_name(getattr(candidates[0], "finish_reason", None)) in _BLOCKED_FINISH_REASONS
        )
        if blocked:
            raise LLMOutputError("Gemini chặn phản hồi này.", code="llm_blocked") from None

    @staticmethod
    def _log_success(call_name: str, model: str, usage: LLMUsage, started: float) -> None:
        logger.info(
            "llm_call",
            extra={
                "event": "llm_call",
                "call": call_name,
                "model": model,
                "input_tokens": usage.input_tokens,
                "output_tokens": usage.output_tokens,
                "cached_tokens": usage.cached_input_tokens,
                "latency_ms": round((time.perf_counter() - started) * 1000),
            },
        )

    @staticmethod
    def _log_error(
        call_name: str, model: str, error_code: str, started: float, status: int | None = None
    ) -> None:
        logger.warning(
            "llm_error",
            extra={
                "event": "llm_error",
                "call": call_name,
                "model": model,
                "error_code": error_code,
                "status": status,
                "latency_ms": round((time.perf_counter() - started) * 1000),
            },
        )


# Ràng buộc độ dài, pattern, số phần tử, khoảng số làm Gemini báo 400 "schema produces a constraint
# that has too many states". Bỏ chúng khỏi schema gửi đi; pydantic vẫn kiểm đủ ở `_usable_text`.
_PROVIDER_SCHEMA_DROP: frozenset[str] = frozenset(
    {
        "minLength",
        "maxLength",
        "pattern",
        "format",
        "minItems",
        "maxItems",
        "minimum",
        "maximum",
        "exclusiveMinimum",
        "exclusiveMaximum",
    }
)


# Khóa mà giá trị là map tên -> schema: tên field (vd field tên `pattern`) không được bị bỏ.
_SCHEMA_MAP_KEYS: frozenset[str] = frozenset({"properties", "$defs", "definitions"})


def _schema_map(node: Any) -> Any:
    """Giữ nguyên mọi tên trong map, chỉ rút gọn từng schema con."""
    if isinstance(node, dict):
        return {name: _provider_schema(sub) for name, sub in node.items()}
    return _provider_schema(node)


def _provider_schema(node: Any) -> Any:
    """Schema gửi Gemini: giữ cấu trúc, enum, required; bỏ ràng buộc ở `_PROVIDER_SCHEMA_DROP`."""
    if isinstance(node, dict):
        return {
            key: _schema_map(value) if key in _SCHEMA_MAP_KEYS else _provider_schema(value)
            for key, value in node.items()
            if key not in _PROVIDER_SCHEMA_DROP
        }
    if isinstance(node, list):
        return [_provider_schema(item) for item in node]
    return node


def _usable_text(response: Any, output_type: type[BaseModel] | None) -> str | None:
    """Văn bản dùng được của một lần thử, hoặc `None` nếu cần gọi lại (rỗng, cụt, sai schema)."""
    try:
        raw_text = response.text
    except (ValueError, TypeError):  # SDK có thể raise khi không có phần text
        raw_text = None
    if not isinstance(raw_text, str) or not raw_text.strip():
        return None
    if output_type is None:
        return raw_text
    candidates = getattr(response, "candidates", None) or ()
    if candidates and _enum_name(getattr(candidates[0], "finish_reason", None)) == "MAX_TOKENS":
        return None
    try:
        output_type.model_validate_json(raw_text)
    except ValidationError:
        return None
    return raw_text


def _usage_of(response: Any) -> LLMUsage:
    """Số token của một lần thử; `output_tokens` gồm cả token thinking, trường `None` tính 0."""
    metadata = getattr(response, "usage_metadata", None)
    if metadata is None:
        return LLMUsage(0, 0, 0)
    thoughts = getattr(metadata, "thoughts_token_count", None) or 0
    return LLMUsage(
        input_tokens=getattr(metadata, "prompt_token_count", None) or 0,
        output_tokens=(getattr(metadata, "candidates_token_count", None) or 0) + thoughts,
        cached_input_tokens=getattr(metadata, "cached_content_token_count", None) or 0,
    )


def _add_usage(left: LLMUsage, right: LLMUsage) -> LLMUsage:
    return LLMUsage(
        input_tokens=left.input_tokens + right.input_tokens,
        output_tokens=left.output_tokens + right.output_tokens,
        cached_input_tokens=left.cached_input_tokens + right.cached_input_tokens,
    )
