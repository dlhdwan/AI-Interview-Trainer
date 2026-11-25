"""Unit tests cho port `LLMClient` và adapter `FakeLLM` (chỉ dùng schema công khai)."""

import asyncio

import pytest
from pydantic import BaseModel, ConfigDict, ValidationError

from src.adapters.fake_llm import FakeLLM
from src.core.errors import ExternalProviderError, LLMOutputError
from src.ports.llm import LLMClient, LLMMessage, validate_messages
from src.schemas.public import JdRequirement, TopicPublic


class _MutablePayload(BaseModel):
    """Model cục bộ có danh sách khả biến để kiểm chứng cơ chế deep-copy của FakeLLM."""

    model_config = ConfigDict(extra="forbid")

    items: list[str]


def _make_topic_dict(topic_id: str = "T1") -> dict[str, object]:
    """Tạo dict hợp lệ cho schema TopicPublic."""
    return {
        "topic_id": topic_id,
        "name": "Kiểm soát Data Leakage",
        "stage": "technical",
        "difficulty_tier": "fundamental",
        "jd_requirement_ids": ["R1"],
        "seed_question": "Data leakage xảy ra ở bước tiền xử lý nào?",
        "probe_hints": ["Hỏi về thời điểm chuẩn hóa dữ liệu."],
    }


def _make_jd_req_dict(req_id: str = "R1") -> dict[str, object]:
    """Tạo dict hợp lệ cho schema JdRequirement."""
    return {
        "id": req_id,
        "summary": "Hiểu nguyên lý chia tập train/val/test độc lập.",
        "evidence": "Ứng viên nắm vững quy trình đánh giá mô hình học máy.",
        "topic": "ML_Fundamentals",
        "difficulty_tier": "fundamental",
        "importance": "must",
    }


def test_llm_output_error_inherits_external_provider_error() -> None:
    """LLMOutputError kế thừa ExternalProviderError với mã lỗi và HTTP status chuẩn."""
    err = LLMOutputError("Đầu ra LLM sai cấu trúc JSON.")

    assert isinstance(err, ExternalProviderError)
    assert err.default_code == "llm_invalid_output"
    assert err.default_http_status == 502
    assert err.code == "llm_invalid_output"
    assert err.http_status == 502


def test_llm_message_validation_and_frozen() -> None:
    """LLMMessage chấp nhận user/assistant, bất biến và từ chối nội dung rỗng/role sai/trường lạ."""
    msg = LLMMessage(role="user", content="Xin hãy hỏi câu tiếp theo.")
    assert msg.role == "user"
    with pytest.raises(ValidationError):
        msg.content = "Đổi nội dung"  # type: ignore[misc]

    for bad in (
        {"role": "user", "content": ""},
        {"role": "system", "content": "Không hợp lệ"},
        {"role": "assistant", "content": "Ok", "extra": 1},
    ):
        with pytest.raises(ValidationError):
            LLMMessage.model_validate(bad)


def test_validate_messages_rules() -> None:
    """validate_messages chỉ chấp nhận chuỗi tin nhắn không rỗng và kết thúc bằng 'user'."""
    with pytest.raises(ValueError):
        validate_messages([])

    with pytest.raises(ValueError):
        validate_messages(
            [
                LLMMessage(role="user", content="Câu hỏi 1"),
                LLMMessage(role="assistant", content="Đáp 1"),
            ]
        )

    validate_messages([LLMMessage(role="user", content="Câu hỏi 1")])
    validate_messages(
        [
            LLMMessage(role="user", content="Lượt 1"),
            LLMMessage(role="assistant", content="Phản hồi 1"),
            LLMMessage(role="user", content="Lượt 2"),
        ]
    )


def test_fake_llm_generate_text_fifo_exhaustion_and_usage() -> None:
    """FakeLLM trả văn bản theo FIFO, tính usage tất định, trả bản sao calls và báo lỗi khi hết."""
    llm = FakeLLM(text_responses=["a", "bbbbbbbb"])
    assert llm.provider == "fake"

    system_prompt = "12345678"
    msg = LLMMessage(role="user", content="123456789012")  # len = 12; tổng 8+12 = 20 -> 5 token

    res1 = asyncio.run(llm.generate_text(role="interviewer", system=system_prompt, messages=[msg]))
    res2 = asyncio.run(llm.generate_text(role="interviewer", system=system_prompt, messages=[msg]))

    assert res1.text == "a"
    assert res1.model_id == "fake-llm-v1"
    assert res1.usage.input_tokens == (len(system_prompt) + len(msg.content)) // 4
    assert res1.usage.output_tokens == len("a") // 4
    assert res1.usage.cached_input_tokens == 0

    assert res2.text == "bbbbbbbb"
    assert res2.usage.output_tokens == len("bbbbbbbb") // 4

    calls_copy = llm.calls
    assert len(calls_copy) == 2
    calls_copy.clear()
    assert len(llm.calls) == 2

    with pytest.raises(RuntimeError):
        asyncio.run(llm.generate_text(role="interviewer", system=system_prompt, messages=[msg]))


def test_fake_llm_generate_text_raises_queued_exception_and_validates_messages() -> None:
    """generate_text ném ValueError khi messages sai và ném đúng Exception đã xếp trong hàng đợi."""
    llm = FakeLLM(text_responses=[ExternalProviderError("x"), "câu tiếp theo"])

    with pytest.raises(ValueError):
        asyncio.run(
            llm.generate_text(
                role="interviewer",
                system="sys",
                messages=[LLMMessage(role="assistant", content="Sai vai cuối")],
            )
        )

    valid_msgs = [LLMMessage(role="user", content="Xin chào")]
    with pytest.raises(ExternalProviderError, match="x"):
        asyncio.run(llm.generate_text(role="interviewer", system="sys", messages=valid_msgs))

    res = asyncio.run(llm.generate_text(role="interviewer", system="sys", messages=valid_msgs))
    assert res.text == "câu tiếp theo"


def test_fake_llm_generate_structured_handles_dict_errors_and_exhaustion() -> None:
    """generate_structured: dict hợp lệ, dict lỗi schema, sai kiểu, Exception và hết hàng."""
    wrong_instance = JdRequirement.model_validate(_make_jd_req_dict("R1"))
    llm = FakeLLM(
        structured_responses={
            TopicPublic: [
                _make_topic_dict("T1"),
                {"topic_id": "sai_dinh_dang"},
                wrong_instance,
                ExternalProviderError("x"),
            ]
        }
    )
    msgs = [LLMMessage(role="user", content="Tạo chủ đề công khai.")]

    with pytest.raises(ValueError):
        asyncio.run(
            llm.generate_structured(
                role="planner",
                system="sys",
                messages=[],
                output_type=TopicPublic,
            )
        )

    ok = asyncio.run(
        llm.generate_structured(
            role="planner",
            system="sys",
            messages=msgs,
            output_type=TopicPublic,
        )
    )
    assert isinstance(ok.parsed, TopicPublic)
    assert ok.parsed.topic_id == "T1"
    assert ok.usage.output_tokens >= 0
    assert ok.usage.cached_input_tokens == 0

    with pytest.raises(LLMOutputError) as exc_info:
        asyncio.run(
            llm.generate_structured(
                role="planner",
                system="sys",
                messages=msgs,
                output_type=TopicPublic,
            )
        )
    assert isinstance(exc_info.value, ExternalProviderError)

    with pytest.raises(TypeError):
        asyncio.run(
            llm.generate_structured(
                role="planner",
                system="sys",
                messages=msgs,
                output_type=TopicPublic,
            )
        )

    with pytest.raises(ExternalProviderError, match="x"):
        asyncio.run(
            llm.generate_structured(
                role="planner",
                system="sys",
                messages=msgs,
                output_type=TopicPublic,
            )
        )

    with pytest.raises(RuntimeError, match="TopicPublic"):
        asyncio.run(
            llm.generate_structured(
                role="planner",
                system="sys",
                messages=msgs,
                output_type=TopicPublic,
            )
        )


def test_fake_llm_concurrent_structured_calls_with_asyncio_gather() -> None:
    """Các hàng đợi tách theo output_type giúp asyncio.gather nhiều schema không lấy nhầm."""
    llm = FakeLLM(
        structured_responses={
            JdRequirement: [_make_jd_req_dict("R1"), _make_jd_req_dict("R2")],
            TopicPublic: [_make_topic_dict("T1"), _make_topic_dict("T2")],
        }
    )
    msgs = [LLMMessage(role="user", content="Sinh dữ liệu theo schema.")]

    async def _run() -> tuple[object, object, object, object]:
        return await asyncio.gather(
            llm.generate_structured(
                role="planner", system="sys", messages=msgs, output_type=TopicPublic
            ),
            llm.generate_structured(
                role="extractor", system="sys", messages=msgs, output_type=JdRequirement
            ),
            llm.generate_structured(
                role="planner", system="sys", messages=msgs, output_type=TopicPublic
            ),
            llm.generate_structured(
                role="extractor", system="sys", messages=msgs, output_type=JdRequirement
            ),
        )

    t1, r1, t2, r2 = asyncio.run(_run())
    assert isinstance(t1.parsed, TopicPublic) and t1.parsed.topic_id == "T1"  # type: ignore[attr-defined]
    assert isinstance(r1.parsed, JdRequirement) and r1.parsed.id == "R1"  # type: ignore[attr-defined]
    assert isinstance(t2.parsed, TopicPublic) and t2.parsed.topic_id == "T2"  # type: ignore[attr-defined]
    assert isinstance(r2.parsed, JdRequirement) and r2.parsed.id == "R2"  # type: ignore[attr-defined]


def test_fake_llm_returns_deep_copy_of_structured_models() -> None:
    """FakeLLM trả bản sao sâu để chỉnh sửa object trả về không ảnh hưởng nguồn/lần gọi sau."""
    frozen_topic = TopicPublic.model_validate(_make_topic_dict("T1"))
    mutable_src = _MutablePayload(items=["a"])

    llm = FakeLLM(
        structured_responses={
            TopicPublic: [frozen_topic],
            _MutablePayload: [mutable_src, mutable_src],
        }
    )
    msgs = [LLMMessage(role="user", content="Trả model đã xếp sẵn.")]

    topic_res = asyncio.run(
        llm.generate_structured(
            role="planner", system="sys", messages=msgs, output_type=TopicPublic
        )
    )
    assert topic_res.parsed == frozen_topic
    assert topic_res.parsed is not frozen_topic

    first = asyncio.run(
        llm.generate_structured(
            role="planner", system="sys", messages=msgs, output_type=_MutablePayload
        )
    )
    first.parsed.items.append("b")

    second = asyncio.run(
        llm.generate_structured(
            role="planner", system="sys", messages=msgs, output_type=_MutablePayload
        )
    )
    assert mutable_src.items == ["a"]
    assert second.parsed.items == ["a"]
    assert second.parsed is not first.parsed


async def _invoke_through_protocol(client: LLMClient) -> tuple[str, str, TopicPublic]:
    """Hàm chỉ nhận kiểu giao thức LLMClient để xác minh FakeLLM khớp hợp đồng."""
    msgs = [LLMMessage(role="user", content="12345678")]
    text_res = await client.generate_text(
        role="interviewer",
        system="1234",
        messages=msgs,
        max_output_tokens=128,
    )
    struct_res = await client.generate_structured(
        role="judge",
        system="12345678",
        messages=[
            LLMMessage(role="user", content="1234"),
            LLMMessage(role="assistant", content="1234"),
            LLMMessage(role="user", content="12345678"),
        ],
        output_type=TopicPublic,
        max_output_tokens=256,
    )
    return client.provider, text_res.text, struct_res.parsed


def test_fake_llm_records_calls_and_satisfies_llm_client_protocol() -> None:
    """FakeLLM thỏa giao thức LLMClient và ghi đầy đủ thông tin FakeLLMCall + input_tokens."""
    llm = FakeLLM(
        text_responses=["Câu hỏi tiếp theo?"],
        structured_responses={TopicPublic: [_make_topic_dict("T1")]},
        model_id="fake-test-model",
    )

    provider, text, parsed = asyncio.run(_invoke_through_protocol(llm))
    assert provider == "fake"
    assert text == "Câu hỏi tiếp theo?"
    assert parsed.topic_id == "T1"

    calls = llm.calls
    assert len(calls) == 2

    text_call, struct_call = calls
    assert text_call.kind == "text"
    assert text_call.role == "interviewer"
    assert text_call.system == "1234"
    assert isinstance(text_call.messages, tuple)
    assert [m.content for m in text_call.messages] == ["12345678"]
    assert text_call.output_type is None

    assert struct_call.kind == "structured"
    assert struct_call.role == "judge"
    assert struct_call.system == "12345678"
    assert isinstance(struct_call.messages, tuple)
    assert len(struct_call.messages) == 3
    assert struct_call.output_type is TopicPublic
