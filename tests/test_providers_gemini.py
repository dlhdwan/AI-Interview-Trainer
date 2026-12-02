"""Unit tests cho adapter Gemini LLM (`src.adapters.gemini_llm`)."""

import asyncio
import json
import logging
import socket
from collections.abc import Awaitable, Callable, Sequence
from types import SimpleNamespace
from typing import Any

import pytest
from pydantic import BaseModel, ConfigDict, Field

from src.adapters.gemini_llm import GeminiLLMClient
from src.core.config import Settings
from src.core.errors import ConfigurationError, ExternalProviderError, LLMOutputError
from src.core.logging import SafeJsonFormatter
from src.ports.llm import LLMMessage, LLMRole, LLMUsage


class _DemoOutput(BaseModel):
    """Schema Pydantic nhỏ dùng để kiểm thử structured output."""

    model_config = ConfigDict(extra="forbid")

    answer: str = Field(min_length=1)
    score: int = Field(ge=0, le=10)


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


def _make_settings(**overrides: Any) -> Settings:
    """Tạo Settings độc lập không đọc .env với khóa giả hợp lệ cho Gemini."""
    defaults: dict[str, Any] = {
        "_env_file": None,
        "llm_provider": "gemini",
        "llm_api_key": "test-gemini-key",
        "agent1_model": "gemini-agent1-test",
        "agent2_model": "gemini-agent2-test",
        "extractor_model": "gemini-extractor-test",
        "llm_max_retries": 2,
        "llm_schema_retries": 1,
    }
    defaults.update(overrides)
    return Settings(**defaults)


def _make_response(
    *,
    text: str | None = '{"answer": "ok", "score": 8}',
    finish_reason: str = "STOP",
    block_reason: str | None = None,
    candidates: list[Any] | None = None,
    prompt_tokens: int | None = 10,
    candidates_tokens: int | None = 5,
    thoughts_tokens: int | None = 0,
    cached_tokens: int | None = 0,
    include_usage: bool = True,
) -> SimpleNamespace:
    """Tạo object phản hồi giả mô phỏng cấu trúc GenerateContentResponse của SDK Gemini."""
    resolved_candidates = (
        [SimpleNamespace(finish_reason=finish_reason)] if candidates is None else candidates
    )
    prompt_feedback = (
        SimpleNamespace(block_reason=block_reason) if block_reason is not None else None
    )
    usage_metadata = (
        SimpleNamespace(
            prompt_token_count=prompt_tokens,
            candidates_token_count=candidates_tokens,
            thoughts_token_count=thoughts_tokens,
            cached_content_token_count=cached_tokens,
        )
        if include_usage
        else None
    )
    return SimpleNamespace(
        text=text,
        candidates=resolved_candidates,
        prompt_feedback=prompt_feedback,
        usage_metadata=usage_metadata,
    )


class _FakeGeminiModels:
    """Mô phỏng `client.aio.models` của SDK google-genai."""

    def __init__(
        self,
        responses: Sequence[Any],
        *,
        yield_event_loop: bool = False,
    ) -> None:
        self._queue: list[Any] = list(responses)
        self._yield_event_loop = yield_event_loop
        self.calls: list[dict[str, Any]] = []

    async def generate_content(self, **kwargs: Any) -> Any:
        """Ghi lại tham số gọi SDK và trả phản hồi hoặc raise lỗi kế tiếp."""
        self.calls.append(kwargs)
        if self._yield_event_loop:
            await asyncio.sleep(0)
        if not self._queue:
            raise RuntimeError("Hết kịch bản phản hồi giả cho Gemini.")
        item = self._queue.pop(0)
        if isinstance(item, BaseException):
            raise item
        return item


class _FakeGeminiSdk:
    """Client SDK Gemini giả tiêm qua tham số `client=`."""

    def __init__(
        self,
        responses: Sequence[Any],
        *,
        yield_event_loop: bool = False,
    ) -> None:
        self.models = _FakeGeminiModels(responses, yield_event_loop=yield_event_loop)
        self.aio = SimpleNamespace(models=self.models)


def _field(obj: Any, name: str, default: Any = None) -> Any:
    """Đọc trường theo cả dạng thuộc tính lẫn dict để không phụ thuộc kiểu nội bộ SDK."""
    if isinstance(obj, dict):
        return obj.get(name, default)
    return getattr(obj, name, default)


def _extract_part_text(content: Any) -> str:
    """Trích toàn bộ text ghép từ các `parts` của một mục trong `contents`."""
    parts = _field(content, "parts", ()) or ()
    texts: list[str] = []
    for part in parts:
        if isinstance(part, str):
            texts.append(part)
        else:
            part_text = _field(part, "text")
            if part_text is not None:
                texts.append(part_text)
    return "".join(texts)


def _make_gemini_api_error(status_code: int, message: str) -> Exception:
    """Dựng lỗi `ClientError`/`ServerError` thật của `google.genai.errors` khi SDK có sẵn."""
    genai_errors = pytest.importorskip("google.genai.errors")
    err_cls = genai_errors.ServerError if status_code >= 500 else genai_errors.ClientError
    return err_cls(status_code, {"error": {"message": message}})


def _make_noop_sleep() -> tuple[list[float], Callable[[float], Awaitable[None]]]:
    """Tạo hàm `sleep` async giả ghi lại thời gian chờ mà không ngủ thật."""
    sleeps: list[float] = []

    async def _fake_sleep(seconds: float) -> None:
        sleeps.append(seconds)

    return sleeps, _fake_sleep


def test_gemini_provider_and_model_selection_by_role() -> None:
    """Kiểm tra tên provider và chọn đúng model theo vai trò kể cả fallback extractor."""
    sdk_full = _FakeGeminiSdk([_make_response(text="xin chào")])
    client = GeminiLLMClient(_make_settings(), client=sdk_full)

    assert client.provider == "gemini"
    assert client.model_for("planner") == "gemini-agent1-test"
    assert client.model_for("judge") == "gemini-agent1-test"
    assert client.model_for("interviewer") == "gemini-agent2-test"
    assert client.model_for("extractor") == "gemini-extractor-test"

    result = asyncio.run(
        client.generate_text(
            role="interviewer",
            system="sys",
            messages=[LLMMessage(role="user", content="hi")],
        )
    )
    assert result.model_id == "gemini-agent2-test"
    assert sdk_full.models.calls[0]["model"] == "gemini-agent2-test"

    client_fallback = GeminiLLMClient(_make_settings(extractor_model=""), client=_FakeGeminiSdk([]))
    assert client_fallback.model_for("extractor") == "gemini-agent1-test"


@pytest.mark.parametrize(
    "overrides",
    [
        {"llm_api_key": None},
        {"agent1_model": ""},
        {"agent2_model": ""},
    ],
)
def test_gemini_init_validates_key_models_and_hides_key(overrides: dict[str, Any]) -> None:
    """Thiếu API key hoặc model bắt buộc báo ConfigurationError; repr không lộ key."""
    with pytest.raises(ConfigurationError):
        GeminiLLMClient(_make_settings(**overrides), client=_FakeGeminiSdk([]))

    canary_key = "test-gemini-secret-canary"
    client = GeminiLLMClient(
        _make_settings(llm_api_key=canary_key),
        client=_FakeGeminiSdk([]),
    )
    assert canary_key not in repr(client)
    assert canary_key not in str(client)
    for attr_val in vars(client).values():
        assert canary_key not in repr(attr_val)


def test_gemini_merges_consecutive_user_messages_and_sets_system_instruction() -> None:
    """Gộp các lượt user liên tiếp, map assistant->model, và tách system_instruction."""
    sdk = _FakeGeminiSdk(
        [
            _make_response(text="ok 1"),
            _make_response(text="ok 2"),
        ]
    )
    client = GeminiLLMClient(_make_settings(), client=sdk)

    messages = [
        LLMMessage(role="user", content="a"),
        LLMMessage(role="user", content="b"),
        LLMMessage(role="assistant", content="c"),
        LLMMessage(role="user", content="d"),
    ]
    asyncio.run(client.generate_text(role="planner", system="system prompt", messages=messages))

    first_call = sdk.models.calls[0]
    contents = first_call["contents"]
    assert len(contents) == 3
    assert [_field(item, "role") for item in contents] == ["user", "model", "user"]
    assert _extract_part_text(contents[0]) == "a\n\nb"
    assert _extract_part_text(contents[1]) == "c"
    assert _extract_part_text(contents[2]) == "d"

    config = first_call["config"]
    assert _field(config, "system_instruction") == "system prompt"
    for item in contents:
        assert "system prompt" not in _extract_part_text(item)

    asyncio.run(
        client.generate_text(
            role="planner",
            system="",
            messages=[LLMMessage(role="user", content="only user")],
        )
    )
    second_config = sdk.models.calls[1]["config"]
    assert _field(second_config, "system_instruction") is None


@pytest.mark.parametrize(
    "bad_messages",
    [
        [],
        [
            LLMMessage(role="user", content="hỏi"),
            LLMMessage(role="assistant", content="đáp"),
        ],
    ],
)
def test_gemini_rejects_empty_or_assistant_ending_messages(
    bad_messages: list[LLMMessage],
) -> None:
    """Messages rỗng hoặc kết thúc bằng assistant raise ValueError và không gọi SDK."""
    sdk = _FakeGeminiSdk([_make_response(text="unused")])
    client = GeminiLLMClient(_make_settings(), client=sdk)

    with pytest.raises(ValueError):
        asyncio.run(client.generate_text(role="planner", system="sys", messages=bad_messages))
    with pytest.raises(ValueError):
        asyncio.run(
            client.generate_structured(
                role="planner",
                system="sys",
                messages=bad_messages,
                output_type=_DemoOutput,
            )
        )
    assert sdk.models.calls == []


def test_gemini_passes_max_output_tokens_only_when_set() -> None:
    """Truyền `max_output_tokens` vào config khi có giá trị và để None khi không đặt."""
    sdk = _FakeGeminiSdk([_make_response(text="one"), _make_response(text="two")])
    client = GeminiLLMClient(_make_settings(), client=sdk)
    msgs = [LLMMessage(role="user", content="hi")]

    asyncio.run(
        client.generate_text(role="planner", system="s", messages=msgs, max_output_tokens=256)
    )
    asyncio.run(
        client.generate_text(role="planner", system="s", messages=msgs, max_output_tokens=None)
    )

    assert _field(sdk.models.calls[0]["config"], "max_output_tokens") == 256
    assert _field(sdk.models.calls[1]["config"], "max_output_tokens") is None


def test_gemini_generate_structured_success() -> None:
    """Structured output hợp lệ được validate lại bằng Pydantic và gửi config JSON schema."""
    payload = json.dumps({"answer": "RAG dùng retriever", "score": 9})
    sdk = _FakeGeminiSdk([_make_response(text=payload, prompt_tokens=15, candidates_tokens=7)])
    client = GeminiLLMClient(_make_settings(), client=sdk)

    result = asyncio.run(
        client.generate_structured(
            role="judge",
            system="sys",
            messages=[LLMMessage(role="user", content="chấm")],
            output_type=_DemoOutput,
        )
    )

    assert result.parsed == _DemoOutput(answer="RAG dùng retriever", score=9)
    assert result.model_id == "gemini-agent1-test"
    assert result.usage == LLMUsage(input_tokens=15, output_tokens=7, cached_input_tokens=0)

    config = sdk.models.calls[0]["config"]
    assert _field(config, "response_mime_type") == "application/json"
    has_schema = (
        _field(config, "response_schema") is not None
        or _field(config, "response_json_schema") is not None
    )
    assert has_schema


def test_gemini_generate_structured_retries_broken_json_and_sums_usage() -> None:
    """JSON hỏng ở lần 1 tự thử lại, cộng dồn usage và không nhồi JSON hỏng vào lần sau."""
    broken_text = "{broken_CANARY_RETRY"
    valid_text = '{"answer": "ok", "score": 7}'
    sdk = _FakeGeminiSdk(
        [
            _make_response(
                text=broken_text,
                prompt_tokens=30,
                candidates_tokens=10,
                thoughts_tokens=5,
                cached_tokens=4,
            ),
            _make_response(
                text=valid_text,
                prompt_tokens=30,
                candidates_tokens=12,
                thoughts_tokens=3,
                cached_tokens=6,
            ),
        ]
    )
    client = GeminiLLMClient(_make_settings(llm_schema_retries=1), client=sdk)

    result = asyncio.run(
        client.generate_structured(
            role="planner",
            system="sys",
            messages=[LLMMessage(role="user", content="plan")],
            output_type=_DemoOutput,
        )
    )

    assert len(sdk.models.calls) == 2
    assert result.parsed == _DemoOutput(answer="ok", score=7)
    assert result.usage == LLMUsage(input_tokens=60, output_tokens=30, cached_input_tokens=10)

    second_call = sdk.models.calls[1]
    second_system = _field(second_call["config"], "system_instruction") or ""
    assert broken_text not in second_system
    for content in second_call["contents"]:
        assert broken_text not in _extract_part_text(content)


def test_gemini_generate_structured_schema_failure_raises_without_cause_or_leak(
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Sai schema quá số lần thử lại raise LLMOutputError sạch, không __cause__, không lộ canary."""
    canary = "CANARY_OUT_42"
    bad_json = json.dumps({"answer": canary, "score": 999})
    sdk = _FakeGeminiSdk([_make_response(text=bad_json), _make_response(text=bad_json)])
    client = GeminiLLMClient(_make_settings(llm_schema_retries=1), client=sdk)

    with caplog.at_level(logging.DEBUG), pytest.raises(LLMOutputError) as exc_info:
        asyncio.run(
            client.generate_structured(
                role="planner",
                system="sys",
                messages=[LLMMessage(role="user", content="go")],
                output_type=_DemoOutput,
            )
        )

    exc = exc_info.value
    assert len(sdk.models.calls) == 2
    assert exc.__cause__ is None
    assert exc.__suppress_context__ is True
    assert canary not in str(exc)

    formatter = SafeJsonFormatter()
    for record in caplog.records:
        assert canary not in record.getMessage()
        assert canary not in formatter.format(record)


def test_gemini_generate_structured_max_tokens_retries_then_raises() -> None:
    """finish_reason=MAX_TOKENS với JSON cụt bị coi là lỗi đầu ra và thử lại theo schema_retries."""
    truncated = '{"answer": "bị cụt'
    sdk = _FakeGeminiSdk(
        [
            _make_response(text=truncated, finish_reason="MAX_TOKENS"),
            _make_response(text=truncated, finish_reason="MAX_TOKENS"),
        ]
    )
    client = GeminiLLMClient(_make_settings(llm_schema_retries=1), client=sdk)

    with pytest.raises(LLMOutputError) as exc_info:
        asyncio.run(
            client.generate_structured(
                role="planner",
                system="sys",
                messages=[LLMMessage(role="user", content="go")],
                output_type=_DemoOutput,
            )
        )

    assert len(sdk.models.calls) == 2
    assert exc_info.value.__cause__ is None


@pytest.mark.parametrize(
    "response_kwargs",
    [
        {"candidates": []},
        {"block_reason": "SAFETY"},
        {"finish_reason": "SAFETY"},
    ],
)
def test_gemini_blocked_response_raises_llm_blocked_without_retry(
    response_kwargs: dict[str, Any],
) -> None:
    """Phản hồi bị chặn raise LLMOutputError(code='llm_blocked') ngay, không thử lại."""
    sdk = _FakeGeminiSdk(
        [
            _make_response(text='{"answer": "x", "score": 1}', **response_kwargs),
            _make_response(text='{"answer": "y", "score": 2}'),
        ]
    )
    client = GeminiLLMClient(
        _make_settings(llm_schema_retries=2, llm_max_retries=2),
        client=sdk,
    )

    with pytest.raises(LLMOutputError) as exc_info:
        asyncio.run(
            client.generate_structured(
                role="planner",
                system="sys",
                messages=[LLMMessage(role="user", content="go")],
                output_type=_DemoOutput,
            )
        )

    assert exc_info.value.code == "llm_blocked"
    assert exc_info.value.__cause__ is None
    assert len(sdk.models.calls) == 1


def test_gemini_retries_transient_503_then_succeeds_with_backoff() -> None:
    """Lỗi 503 tạm thời được retry với backoff rồi trả kết quả thành công."""
    err_503 = _make_gemini_api_error(503, "Service unavailable")
    sdk = _FakeGeminiSdk([err_503, _make_response(text="recovered")])
    sleeps, fake_sleep = _make_noop_sleep()
    client = GeminiLLMClient(
        _make_settings(llm_max_retries=2),
        client=sdk,
        sleep=fake_sleep,
        rng=lambda: 0.5,
    )

    result = asyncio.run(
        client.generate_text(
            role="planner",
            system="sys",
            messages=[LLMMessage(role="user", content="ping")],
        )
    )

    assert result.text == "recovered"
    assert len(sdk.models.calls) == 2
    assert len(sleeps) == 1
    assert 0.5 <= sleeps[0] <= 2.0


def test_gemini_429_exhausts_retries_raises_rate_limited() -> None:
    """Lỗi 429 liên tiếp hết lượt retry raise ExternalProviderError(code='llm_rate_limited')."""
    errors = [_make_gemini_api_error(429, "Quota exceeded") for _ in range(3)]
    sdk = _FakeGeminiSdk(errors)
    sleeps, fake_sleep = _make_noop_sleep()
    client = GeminiLLMClient(
        _make_settings(llm_max_retries=2),
        client=sdk,
        sleep=fake_sleep,
        rng=lambda: 0.0,
    )

    with pytest.raises(ExternalProviderError) as exc_info:
        asyncio.run(
            client.generate_text(
                role="interviewer",
                system="sys",
                messages=[LLMMessage(role="user", content="ping")],
            )
        )

    assert exc_info.value.code == "llm_rate_limited"
    assert exc_info.value.__cause__ is None
    assert exc_info.value.__suppress_context__ is True
    assert len(sdk.models.calls) == 3
    assert len(sleeps) == 2


@pytest.mark.parametrize(
    ("status_code", "expected_code"),
    [
        (400, "llm_provider_error"),
        (401, "llm_auth_error"),
        (403, "llm_auth_error"),
    ],
)
def test_gemini_non_retryable_4xx_maps_errors_without_retry(
    status_code: int,
    expected_code: str,
) -> None:
    """Lỗi 400/401/403 không retry, map đúng error code và không lộ body lỗi SDK."""
    canary_body = "CANARY_SDK_BODY_99"
    err = _make_gemini_api_error(status_code, canary_body)
    sdk = _FakeGeminiSdk([err])
    sleeps, fake_sleep = _make_noop_sleep()
    client = GeminiLLMClient(_make_settings(llm_max_retries=2), client=sdk, sleep=fake_sleep)

    with pytest.raises(ExternalProviderError) as exc_info:
        asyncio.run(
            client.generate_text(
                role="judge",
                system="sys",
                messages=[LLMMessage(role="user", content="ping")],
            )
        )

    assert exc_info.value.code == expected_code
    assert exc_info.value.__cause__ is None
    assert canary_body not in str(exc_info.value)
    assert len(sdk.models.calls) == 1
    assert sleeps == []


def test_gemini_timeout_asyncio_retries_then_raises_llm_timeout() -> None:
    """Timeout từ asyncio được retry rồi raise ExternalProviderError(code='llm_timeout')."""
    sdk = _FakeGeminiSdk([TimeoutError("timed out"), TimeoutError("timed out")])
    sleeps, fake_sleep = _make_noop_sleep()
    client = GeminiLLMClient(
        _make_settings(llm_max_retries=1),
        client=sdk,
        sleep=fake_sleep,
        rng=lambda: 0.2,
    )

    with pytest.raises(ExternalProviderError) as exc_info:
        asyncio.run(
            client.generate_text(
                role="planner",
                system="sys",
                messages=[LLMMessage(role="user", content="ping")],
            )
        )

    assert exc_info.value.code == "llm_timeout"
    assert exc_info.value.__cause__ is None
    assert len(sdk.models.calls) == 2
    assert len(sleeps) == 1


def test_gemini_timeout_httpx_retries_then_raises_llm_timeout() -> None:
    """Timeout từ httpx được retry rồi raise ExternalProviderError(code='llm_timeout')."""
    httpx = pytest.importorskip("httpx")
    sdk = _FakeGeminiSdk([httpx.ReadTimeout("read timeout"), httpx.ReadTimeout("read timeout")])
    sleeps, fake_sleep = _make_noop_sleep()
    client = GeminiLLMClient(
        _make_settings(llm_max_retries=1),
        client=sdk,
        sleep=fake_sleep,
        rng=lambda: 0.1,
    )

    with pytest.raises(ExternalProviderError) as exc_info:
        asyncio.run(
            client.generate_text(
                role="planner",
                system="sys",
                messages=[LLMMessage(role="user", content="ping")],
            )
        )

    assert exc_info.value.code == "llm_timeout"
    assert exc_info.value.__cause__ is None
    assert len(sdk.models.calls) == 2
    assert len(sleeps) == 1


def test_gemini_usage_includes_thoughts_and_handles_none_fields() -> None:
    """Usage cộng thoughts_token_count vào output_tokens và chuyển None về 0."""
    sdk = _FakeGeminiSdk(
        [
            _make_response(
                text="first",
                prompt_tokens=100,
                candidates_tokens=20,
                thoughts_tokens=5,
                cached_tokens=40,
            ),
            _make_response(
                text="second",
                prompt_tokens=None,
                candidates_tokens=None,
                thoughts_tokens=None,
                cached_tokens=None,
            ),
            _make_response(text="third", include_usage=False),
        ]
    )
    client = GeminiLLMClient(_make_settings(), client=sdk)
    msgs = [LLMMessage(role="user", content="q")]

    r1 = asyncio.run(client.generate_text(role="planner", system="s", messages=msgs))
    r2 = asyncio.run(client.generate_text(role="planner", system="s", messages=msgs))
    r3 = asyncio.run(client.generate_text(role="planner", system="s", messages=msgs))

    assert r1.usage == LLMUsage(input_tokens=100, output_tokens=25, cached_input_tokens=40)
    assert r2.usage == LLMUsage(input_tokens=0, output_tokens=0, cached_input_tokens=0)
    assert r3.usage == LLMUsage(input_tokens=0, output_tokens=0, cached_input_tokens=0)


def test_gemini_generate_text_success_and_empty_text_retries() -> None:
    """generate_text trả đúng văn bản; văn bản rỗng 2 lần raise LLMOutputError."""
    sdk_ok = _FakeGeminiSdk([_make_response(text="Câu hỏi phỏng vấn", prompt_tokens=12)])
    client_ok = GeminiLLMClient(_make_settings(), client=sdk_ok)
    res = asyncio.run(
        client_ok.generate_text(
            role="interviewer",
            system="sys",
            messages=[LLMMessage(role="user", content="bắt đầu")],
        )
    )
    assert res.text == "Câu hỏi phỏng vấn"
    assert res.model_id == "gemini-agent2-test"
    assert res.usage.input_tokens == 12

    sdk_empty = _FakeGeminiSdk([_make_response(text="   "), _make_response(text=None)])
    client_empty = GeminiLLMClient(_make_settings(llm_schema_retries=1), client=sdk_empty)
    with pytest.raises(LLMOutputError):
        asyncio.run(
            client_empty.generate_text(
                role="interviewer",
                system="sys",
                messages=[LLMMessage(role="user", content="bắt đầu")],
            )
        )
    assert len(sdk_empty.models.calls) == 2


def test_gemini_logs_safe_metadata_only(caplog: pytest.LogCaptureFixture) -> None:
    """Log JSON chỉ chứa metadata kỹ thuật, tuyệt đối không chứa prompt, đầu ra hay key."""
    sys_canary = "CANARY_SYSTEM_PROMPT_SECRET"
    msg_canary = "CANARY_USER_MESSAGE_SECRET"
    out_canary = "CANARY_OUTPUT_SECRET"
    key_canary = "test-gemini-key-canary-987"
    sdk = _FakeGeminiSdk(
        [
            _make_response(
                text=json.dumps({"answer": out_canary, "score": 6}),
                prompt_tokens=21,
                candidates_tokens=9,
                thoughts_tokens=2,
                cached_tokens=5,
            )
        ]
    )
    client = GeminiLLMClient(_make_settings(llm_api_key=key_canary), client=sdk)

    with caplog.at_level(logging.INFO):
        asyncio.run(
            client.generate_structured(
                role="planner",
                system=sys_canary,
                messages=[LLMMessage(role="user", content=msg_canary)],
                output_type=_DemoOutput,
            )
        )

    formatter = SafeJsonFormatter()
    formatted_records = [json.loads(formatter.format(record)) for record in caplog.records]
    llm_calls = [item for item in formatted_records if item.get("event") == "llm_call"]
    assert len(llm_calls) == 1
    entry = llm_calls[0]
    assert entry["call"] == "planner.structured"
    assert entry["model"] == "gemini-agent1-test"
    assert entry["input_tokens"] == 21
    assert entry["output_tokens"] == 11
    assert entry["cached_tokens"] == 5
    assert isinstance(entry["latency_ms"], int | float)

    for record, formatted in zip(caplog.records, formatted_records, strict=True):
        raw_text = f"{record.getMessage()} {record.__dict__}"
        json_text = json.dumps(formatted, ensure_ascii=False)
        for canary in (sys_canary, msg_canary, out_canary, key_canary):
            assert canary not in raw_text
            assert canary not in json_text


def test_gemini_concurrent_gather_calls_keep_usage_isolated() -> None:
    """Chạy song song 4 lời gọi qua asyncio.gather giữ tách biệt kết quả và usage từng lượt."""
    responses = [
        _make_response(text=f"resp-{idx}", prompt_tokens=10 * idx, candidates_tokens=idx)
        for idx in range(1, 5)
    ]
    sdk = _FakeGeminiSdk(responses, yield_event_loop=True)
    client = GeminiLLMClient(_make_settings(), client=sdk)

    async def _run_batch() -> list[Any]:
        roles: list[LLMRole] = ["planner", "interviewer", "judge", "extractor"]
        tasks = [
            client.generate_text(
                role=role,
                system="sys",
                messages=[LLMMessage(role="user", content=f"msg-{idx}")],
            )
            for idx, role in enumerate(roles, start=1)
        ]
        return await asyncio.gather(*tasks)

    results = asyncio.run(_run_batch())
    assert len(results) == 4
    assert [res.text for res in results] == ["resp-1", "resp-2", "resp-3", "resp-4"]
    assert [res.usage for res in results] == [
        LLMUsage(input_tokens=10, output_tokens=1, cached_input_tokens=0),
        LLMUsage(input_tokens=20, output_tokens=2, cached_input_tokens=0),
        LLMUsage(input_tokens=30, output_tokens=3, cached_input_tokens=0),
        LLMUsage(input_tokens=40, output_tokens=4, cached_input_tokens=0),
    ]


def test_gemini_non_json_http_200_retries_then_raises_llm_output_error(
    caplog: pytest.LogCaptureFixture,
) -> None:
    """HTTP 200 trả body không phải JSON phải retry rồi raise LLMOutputError sạch."""
    canary_body = "<html>CANARY_NON_JSON_HTTP_200</html>"
    errors = [json.JSONDecodeError("Expecting value", canary_body, 0) for _ in range(4)]
    sdk = _FakeGeminiSdk(errors)
    _, fake_sleep = _make_noop_sleep()
    client = GeminiLLMClient(
        _make_settings(llm_schema_retries=1, llm_max_retries=1),
        client=sdk,
        sleep=fake_sleep,
        rng=lambda: 0.0,
    )

    with caplog.at_level(logging.DEBUG), pytest.raises(LLMOutputError) as exc_info:
        asyncio.run(
            client.generate_structured(
                role="planner",
                system="sys",
                messages=[LLMMessage(role="user", content="plan")],
                output_type=_DemoOutput,
            )
        )

    assert len(sdk.models.calls) >= 2
    exc = exc_info.value
    assert exc.__cause__ is None or canary_body not in repr(exc.__cause__)
    assert canary_body not in str(exc)

    formatter = SafeJsonFormatter()
    for record in caplog.records:
        assert canary_body not in record.getMessage()
        assert canary_body not in formatter.format(record)


def test_gemini_non_json_http_200_recovers_on_retry() -> None:
    """HTTP 200 trả non-JSON ở lần đầu sẽ phục hồi khi lần gọi lại trả JSON hợp lệ."""
    sdk = _FakeGeminiSdk(
        [
            json.JSONDecodeError("Expecting value", "<html>bad</html>", 0),
            _make_response(text='{"answer": "ok", "score": 8}'),
        ]
    )
    _, fake_sleep = _make_noop_sleep()
    client = GeminiLLMClient(
        _make_settings(llm_schema_retries=1, llm_max_retries=1),
        client=sdk,
        sleep=fake_sleep,
        rng=lambda: 0.0,
    )

    result = asyncio.run(
        client.generate_structured(
            role="planner",
            system="sys",
            messages=[LLMMessage(role="user", content="plan")],
            output_type=_DemoOutput,
        )
    )

    assert result.parsed == _DemoOutput(answer="ok", score=8)
    assert len(sdk.models.calls) == 2
