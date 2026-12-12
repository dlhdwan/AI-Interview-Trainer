"""Route trả lời câu hỏi (văn bản hoặc giọng nói) và gọi Agent 2 chọn câu kế tiếp."""

import asyncio
import json
import logging
import re
from dataclasses import dataclass
from typing import Final

from fastapi import APIRouter, Depends, Request
from fastapi.exceptions import RequestValidationError
from pydantic import SecretStr, ValidationError

from src.api.deps import (
    LLM_KEY_HEADER,
    STT_KEY_HEADER,
    ApiDeps,
    DepsDep,
    read_api_key_header,
    resolve_interviewer,
    resolve_stt,
)
from src.api.routes.common import notify_safely, read_body, require_origin, session_expiry
from src.api.schemas import AnswerResponse, AnswerTextRequest
from src.api.security import authorize_session
from src.api.views import pending_turn, question_view
from src.core.config import Settings
from src.core.errors import (
    InputValidationError,
    RateLimitExceededError,
    ServiceUnavailableError,
    SessionConflictError,
)
from src.intake.glossary import trim_glossary
from src.intake.pii_redactor import PiiRedactor
from src.intake.pipeline import redact_answer
from src.intake.voice import transcribe_answer, wav_duration_seconds
from src.interview_flow import language_for_stage
from src.ports.session_store import SessionRecord
from src.ports.task_queue import JobRequest
from src.schemas.public import TURN_ID_PATTERN, InterviewTurn, PublicInterviewPlan

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/v1", dependencies=[Depends(require_origin)])

_JSON_TYPE: Final = "application/json"
_TURN_ID_RE: Final = re.compile(TURN_ID_PATTERN)
_TURN_HEADER: Final = "x-turn-id"
_STATUSES_WITH_ANSWERS: Final = frozenset({"interviewing", "scoring", "done"})


@dataclass(frozen=True)
class _AnswerInput:
    """Câu trả lời đã đọc từ request: mã lượt cùng văn bản hoặc audio (đúng một trong hai)."""

    turn_id: str
    text: str | None
    audio: bytes | None


def _validation_error(loc: str, error_type: str) -> RequestValidationError:
    """Lỗi kiểm tra dữ liệu cùng dạng với lỗi của FastAPI (handler chỉ trả `loc` và `type`)."""
    return RequestValidationError([{"loc": ("body", loc), "type": error_type}])


def _parse_text_answer(body: bytes) -> _AnswerInput:
    """Tách body JSON `{turn_id, text}` bằng `AnswerTextRequest`."""
    try:
        payload = AnswerTextRequest.model_validate(json.loads(body))
    except ValidationError as exc:
        raise RequestValidationError(
            [{"loc": ("body", *error["loc"]), "type": error["type"]} for error in exc.errors()]
        ) from None
    except (ValueError, UnicodeDecodeError, RecursionError):
        # JSON lồng quá sâu làm `json.loads` ném RecursionError (không phải ValueError).
        raise _validation_error("body", "json_invalid") from None
    return _AnswerInput(turn_id=payload.turn_id, text=payload.text, audio=None)


async def _read_answer(request: Request) -> _AnswerInput:
    """Đọc câu trả lời: JSON (text) hoặc `audio/*` kèm header `X-Turn-Id`."""
    content_type = request.headers.get("content-type", "").split(";", 1)[0].strip().lower()
    body = await read_body(request)
    if content_type == _JSON_TYPE:
        return _parse_text_answer(body)
    if content_type.startswith("audio/"):
        turn_id = request.headers.get(_TURN_HEADER, "")
        if _TURN_ID_RE.fullmatch(turn_id) is None:
            raise _validation_error("x-turn-id", "string_pattern_mismatch")
        return _AnswerInput(turn_id=turn_id, text=None, audio=body)
    raise InputValidationError(
        "Chỉ nhận câu trả lời dạng JSON hoặc audio.", code="unsupported_media_type", http_status=415
    )


def _replay(record: SessionRecord, turn: InterviewTurn, index: int) -> AnswerResponse:
    """Kết quả đã lưu của một lượt đã trả lời; không gọi lại STT hay LLM."""
    assert record.state is not None  # nơi gọi đã kiểm
    following = record.state.turns[index + 1] if index + 1 < len(record.state.turns) else None
    return AnswerResponse(
        transcript=turn.answer_raw or "",
        status=record.status,
        next=question_view(following, record.technical_language, record.hr_language)
        if following
        else None,
    )


def _plan_redactor(plan: PublicInterviewPlan) -> PiiRedactor:
    """Bộ ẩn PII không ẩn nhầm tên thư viện: giữ Skills và glossary công khai của kế hoạch.

    Cùng nguồn thuật ngữ với glossary gửi STT; thuật ngữ còn nhãn ẩn (`[NAME]`...) bị bỏ.
    """
    terms = [*plan.stage_plan.skills, *plan.glossary]
    return PiiRedactor(protected_terms=[term for term in terms if "[" not in term])


def _redact_typed_answer(text: str, *, plan: PublicInterviewPlan, settings: Settings) -> str:
    """Ẩn PII câu trả lời gõ (đồng bộ: nơi gọi chạy ở thread riêng)."""
    return redact_answer(text, settings=settings, redactor=_plan_redactor(plan))


async def _reserve_audio_budget(deps: ApiDeps, session_id: str, audio: bytes) -> float:
    """Kiểm audio là WAV hợp lệ, đủ thời lượng và còn ngân sách giây STT; trả thời lượng.

    Mọi lỗi đều xảy ra TRƯỚC khi gọi nhà cung cấp STT. Vượt ngân sách chỉ chặn audio (vẫn gõ được).
    """
    settings = deps.settings
    duration = wav_duration_seconds(audio, settings=settings)
    reserved = await deps.sessions.reserve_stt_seconds(
        session_id, seconds=duration, budget=settings.stt_seconds_budget_per_session
    )
    if not reserved:
        raise RateLimitExceededError(
            "Bạn đã dùng hết thời lượng ghi âm của phiên này, hãy gõ câu trả lời.",
            code="stt_budget_exceeded",
        )
    return duration


async def _answer_text(
    deps: ApiDeps,
    record: SessionRecord,
    answer: _AnswerInput,
    *,
    user_stt_key: SecretStr | None = None,
) -> str:
    """Văn bản câu trả lời đã ẩn PII: từ STT (rồi bỏ audio) hoặc từ text gõ."""
    assert record.plan is not None and record.state is not None  # nơi gọi đã kiểm
    plan = record.plan
    if answer.audio is None:
        return await asyncio.to_thread(
            _redact_typed_answer, answer.text or "", plan=plan, settings=deps.settings
        )
    stt = resolve_stt(deps, user_stt_key=user_stt_key)
    if stt is None:
        raise ServiceUnavailableError("Chưa cấu hình nhận dạng giọng nói.", code="stt_unconfigured")
    await _reserve_audio_budget(deps, record.session_id, answer.audio)
    stage = record.state.turns[-1].stage
    transcription = await transcribe_answer(
        stt,
        answer.audio,
        language=language_for_stage(stage, plan.technical_language, plan.hr_language),
        glossary=trim_glossary(
            ", ".join(plan.glossary), max_tokens=deps.settings.stt_prompt_max_tokens
        ),
        settings=deps.settings,
        redactor=_plan_redactor(plan),
    )
    return transcription.text


@router.post("/sessions/{session_id}/answers", response_model=AnswerResponse)
async def submit_answer(session_id: str, request: Request, deps: DepsDep) -> AnswerResponse:
    """Nhận một câu trả lời, ghi vào state và trả câu hỏi kế tiếp hoặc báo đã kết thúc."""
    now = deps.clock()
    record = await authorize_session(request, session_id, sessions=deps.sessions, now=now)
    # Trần số lần gọi theo phiên: tăng bộ đếm TRƯỚC khi gọi STT/LLM, thành công hay lỗi đều tính.
    attempts = await deps.sessions.count_answer_attempt(session_id)
    if attempts > deps.settings.max_answer_attempts_per_session:
        raise RateLimitExceededError(
            "Phiên này đã gửi quá nhiều câu trả lời, vui lòng kết thúc phiên.",
            code="answer_attempts_exceeded",
        )
    answer = await _read_answer(request)
    state, plan = record.state, record.plan
    if state is None or plan is None or record.status not in _STATUSES_WITH_ANSWERS:
        raise SessionConflictError("Phiên không ở trạng thái nhận câu trả lời.")

    # Gửi lại lượt đã trả lời: trả đúng kết quả cũ, không gọi STT/LLM.
    for index, turn in enumerate(state.turns):
        if turn.turn_id == answer.turn_id and turn.answer_raw is not None:
            return _replay(record, turn, index)
    if record.status != "interviewing":
        raise SessionConflictError("Phiên không còn nhận câu trả lời.")
    waiting = pending_turn(state)
    if waiting is None or waiting.turn_id != answer.turn_id:
        raise SessionConflictError("Câu hỏi này không phải câu đang chờ.", code="turn_mismatch")
    elapsed = (now - record.last_activity_at).total_seconds()
    if elapsed < deps.settings.answer_min_interval_seconds:
        raise RateLimitExceededError("Bạn gửi câu trả lời quá nhanh, vui lòng chờ một chút.")

    user_llm_key = read_api_key_header(request, LLM_KEY_HEADER, enabled=deps.settings.byok_enabled)
    user_stt_key = read_api_key_header(request, STT_KEY_HEADER, enabled=deps.settings.byok_enabled)
    interviewer = resolve_interviewer(deps, user_key=user_llm_key, record=record)
    text = await _answer_text(deps, record, answer, user_stt_key=user_stt_key)
    answer = _AnswerInput(turn_id=answer.turn_id, text=None, audio=None)  # bỏ audio khỏi bộ nhớ
    # `respond` gọi `decide_next` ngay trước `apply_decision` trong cùng lời gọi này.
    step = await interviewer.respond(state, plan, turn_id=waiting.turn_id, answer=text, now=now)
    expires_at = session_expiry(deps.settings, now)
    if step.end_reason is not None:
        job = JobRequest(kind="score", session_id=session_id)
        updated = await deps.sessions.update(
            session_id,
            expected_version=record.version,
            now=now,
            expires_at=expires_at,
            status="scoring",
            state=step.state,
            job=job,
        )
        await notify_safely(deps, job)
    else:
        updated = await deps.sessions.update(
            session_id,
            expected_version=record.version,
            now=now,
            expires_at=expires_at,
            state=step.state,
        )
    return AnswerResponse(
        transcript=text,
        status=updated.status,
        next=question_view(step.question_turn, record.technical_language, record.hr_language)
        if step.question_turn is not None
        else None,
    )
