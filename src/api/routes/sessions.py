"""Route vòng đời phiên: tạo, xem, bắt đầu, kết thúc và xóa."""

import logging
from datetime import datetime, timedelta
from typing import Final, get_args

from fastapi import APIRouter, Depends, Request, Response

from src.api.deps import (
    LLM_KEY_HEADER,
    ApiDeps,
    DepsDep,
    RuntimeConfigCache,
    read_api_key_header,
    resolve_interviewer,
    resolve_llm,
)
from src.api.multipart import parse_form
from src.api.routes.common import (
    move_to_scoring,
    notify_safely,
    read_body,
    require_origin,
    session_expiry,
)
from src.api.schemas import CreateSessionResponse, QuestionView, SessionView, StatusResponse
from src.api.security import (
    authorize_session,
    clear_session_cookie,
    client_ip,
    hash_token,
    ip_rate_bucket,
    new_session_credentials,
    set_session_cookie,
)
from src.api.views import pending_turn, question_view, session_view
from src.core.errors import (
    ConfigurationError,
    InputValidationError,
    RateLimitExceededError,
    ServiceUnavailableError,
    SessionConflictError,
    StorageError,
    WaitingRoomFullError,
)
from src.core.key_crypto import encrypt_user_secret
from src.intake.pipeline import build_candidate_input
from src.ports.session_store import RuntimeConfig, SessionRecord
from src.ports.task_queue import JobRequest
from src.schemas.public import IsolatedInterviewSessionState, Language

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/v1", dependencies=[Depends(require_origin)])

_FORM_TEXT_FIELDS: Final = frozenset({"jd", "technical_language", "hr_language", "consent"})
_CV_FIELD: Final = "cv"  # file CV: PDF, DOCX hoặc LaTeX (nhận diện theo nội dung)
_RATE_BUCKET_TTL: Final = timedelta(hours=2)
# Mã lỗi đầu vào phát hiện TRƯỚC lượt gọi LLM trích CV: được trả lại lượt tạo phiên để ứng viên
# sửa rồi gửi lại. Danh sách trắng: mã mới hoặc mã phát sinh sau LLM (`cv_no_projects`,
# `intake_invalid`) mặc nhiên vẫn tính lượt, tránh lạm dụng để gọi LLM không giới hạn.
_REFUNDABLE_INPUT_CODES: Final = frozenset(
    {
        "multipart_invalid",
        "consent_required",
        "technical_language_invalid",
        "hr_language_invalid",
        "jd_empty",
        "jd_too_short",
        "jd_too_long",
        "cv_required",
        "cv_too_large",
        "cv_unsupported_format",
        "cv_legacy_doc",
        "cv_unreadable",
        "cv_encrypted",
        "cv_too_many_pages",
        "cv_no_text_layer",
        "cv_empty",
        "llm_api_key_required",
        "api_key_invalid",
    }
)
_LANGUAGES: Final = frozenset(get_args(Language))
_SERVICE_PAUSED_MESSAGE: Final = "Hệ thống tạm ngừng nhận phiên mới, vui lòng quay lại sau."
_WAITING_ROOM_MESSAGE: Final = "Hệ thống đang đầy, vui lòng thử lại sau ít phút."
_RATE_LIMIT_MESSAGE: Final = "Bạn tạo phiên quá nhiều lần, vui lòng thử lại sau."
_CONSENT_MESSAGE: Final = "Bạn cần đồng ý xử lý dữ liệu để bắt đầu."
_NOT_READY_MESSAGE: Final = "Phiên chưa sẵn sàng để thực hiện thao tác này."


def _active_since(deps: ApiDeps, now: datetime) -> datetime:
    """Mốc hoạt động gần nhất để một phiên còn được tính là đang hoạt động (phòng chờ)."""
    return now - timedelta(minutes=deps.settings.waiting_room_activity_minutes)


async def _check_capacity(
    request: Request, deps: ApiDeps, now: datetime
) -> tuple[RuntimeConfig, str]:
    """Cầu dao, giới hạn theo IP và phòng chờ; chạy trước khi đọc body để tiết kiệm tài nguyên.

    Đây chỉ là kiểm sớm cho đỡ tốn tài nguyên; trần phiên đồng thời được ép lại một cách nguyên
    tử ở `SessionStore.create` (kiểm và chèn trong cùng transaction có khóa).
    """
    settings = deps.settings
    cache: RuntimeConfigCache = request.app.state.runtime_cache
    runtime = await cache.get(deps.sessions, now)
    if not runtime.accept_new_sessions:
        raise ServiceUnavailableError(_SERVICE_PAUSED_MESSAGE)

    ip = client_ip(
        request.headers.get("x-forwarded-for"),
        request.client.host if request.client else None,
        trusted_hops=settings.trusted_proxy_hops,
    )
    bucket = ip_rate_bucket(ip, salt=request.app.state.ip_salt, now=now)
    count = await deps.sessions.increment_rate_limit(bucket, expires_at=now + _RATE_BUCKET_TTL)
    if count > settings.sessions_per_ip_per_hour:
        raise RateLimitExceededError(_RATE_LIMIT_MESSAGE)

    active = await deps.sessions.count_active(active_since=_active_since(deps, now))
    if active >= runtime.max_active_sessions:
        raise WaitingRoomFullError(_WAITING_ROOM_MESSAGE)
    return runtime, bucket


async def _refund_rate_limit(deps: ApiDeps, bucket: str, now: datetime) -> None:
    """Trả lại lượt tạo phiên sau lỗi đầu vào, trong hạn mức lỗi đầu vào của IP mỗi giờ.

    Hạn mức riêng chặn việc gửi file hỏng liên tục để bắt server parse miễn phí. Lỗi lưu trữ
    khi trả lượt chỉ ghi log, không che mất lỗi đầu vào gốc (ứng viên vẫn nhận 422).
    """
    try:
        errors = await deps.sessions.increment_rate_limit(
            f"{bucket}_input_errors", expires_at=now + _RATE_BUCKET_TTL
        )
        if errors <= deps.settings.input_errors_per_ip_per_hour:
            await deps.sessions.release_rate_limit(bucket)
    except StorageError:
        logger.warning("rate_limit_refund_failed", extra={"event": "rate_limit_refund_failed"})


def _technical_language(raw: str | None, default: Language) -> Language:
    """Ngôn ngữ kỹ thuật từ form; thiếu thì dùng mặc định, sai thì báo lỗi."""
    if raw is None or raw == "":
        return default
    if raw not in _LANGUAGES:
        raise InputValidationError(
            "Ngôn ngữ kỹ thuật phải là 'vi' hoặc 'en'.", code="technical_language_invalid"
        )
    return "vi" if raw == "vi" else "en"


def _hr_language(raw: str | None, default: Language) -> Language:
    """Ngôn ngữ phần HR từ form; thiếu thì dùng mặc định, sai thì báo lỗi."""
    if raw is None or raw == "":
        return default
    if raw not in _LANGUAGES:
        raise InputValidationError(
            "Ngôn ngữ phần HR phải là 'vi' hoặc 'en'.", code="hr_language_invalid"
        )
    return "vi" if raw == "vi" else "en"


async def _build_record(
    request: Request, deps: ApiDeps, now: datetime
) -> tuple[SessionRecord, str]:
    """Đọc form, ẩn PII và dựng bản ghi phiên `planning`. Bytes CV bị bỏ ngay sau khi intake."""
    settings = deps.settings
    user_llm_key = read_api_key_header(request, LLM_KEY_HEADER, enabled=deps.settings.byok_enabled)
    llm = resolve_llm(deps, user_key=user_llm_key)
    if user_llm_key is not None and settings.byok_encryption_key is None:
        raise ConfigurationError("Thiếu BYOK_ENCRYPTION_KEY để bảo vệ khóa API người dùng.")
    parsed = parse_form(
        await read_body(request),
        request.headers.get("content-type", ""),
        text_fields=_FORM_TEXT_FIELDS,
        file_field=_CV_FIELD,
        max_field_bytes=settings.request_body_max_bytes,
        max_file_bytes=settings.cv_max_bytes,
    )
    fields = parsed.fields
    if fields.get("consent") != "true":
        raise InputValidationError(_CONSENT_MESSAGE, code="consent_required", http_status=422)
    cv_bytes = parsed.file or None
    language = _technical_language(
        fields.get("technical_language"), settings.default_technical_language
    )
    hr_language = _hr_language(fields.get("hr_language"), settings.default_hr_language)
    intake = await build_candidate_input(
        jd_text=fields.get("jd", ""),
        cv_bytes=cv_bytes,
        cv_filename=parsed.file_name,
        technical_language=language,
        hr_language=hr_language,
        settings=settings,
        llm=llm,
    )
    del cv_bytes, parsed  # bytes CV không còn được giữ sau intake
    session_id, token = new_session_credentials()
    llm_api_key_enc: str | None = None
    if user_llm_key is not None:
        assert settings.byok_encryption_key is not None  # đã kiểm ở đầu hàm
        llm_api_key_enc = encrypt_user_secret(
            user_llm_key.get_secret_value(),
            master_key=settings.byok_encryption_key,
            session_id=session_id,
        )
    record = SessionRecord(
        session_id=session_id,
        status="planning",
        token_hash=hash_token(token),
        technical_language=language,
        hr_language=hr_language,
        consent_at=now,
        candidate=intake.candidate,
        llm_api_key_enc=llm_api_key_enc,
        created_at=now,
        last_activity_at=now,
        expires_at=session_expiry(settings, now),
    )
    return record, token


@router.post("/sessions", response_model=CreateSessionResponse, status_code=202)
async def create_session(
    request: Request, response: Response, deps: DepsDep
) -> CreateSessionResponse:
    """Tạo phiên: kiểm năng lực hệ thống, nhận form, ẩn PII, lưu và xếp job lập kế hoạch."""
    now = deps.clock()
    runtime, bucket = await _check_capacity(request, deps, now)
    try:
        record, token = await _build_record(request, deps, now)
    except InputValidationError as exc:
        if exc.code in _REFUNDABLE_INPUT_CODES:
            await _refund_rate_limit(deps, bucket, now)
        raise
    job = JobRequest(kind="plan", session_id=record.session_id)
    await deps.sessions.create(
        record,
        job=job,
        max_active_sessions=runtime.max_active_sessions,
        active_since=_active_since(deps, now),
    )
    await notify_safely(deps, job)
    set_session_cookie(
        response,
        record.session_id,
        token,
        secure=deps.settings.cookie_secure,
        max_age=deps.settings.session_ttl_hours * 3600,
    )
    logger.info(
        "session_created", extra={"event": "session_created", "session_id": record.session_id}
    )
    return CreateSessionResponse(session_id=record.session_id, status=record.status)


def _overdue(record: SessionRecord, deps: ApiDeps, now: datetime) -> bool:
    """Phiên đang phỏng vấn đã quá trần thời gian cộng thời gian ân hạn (tắt khi không đặt trần)."""
    settings = deps.settings
    if settings.interview_time_limit_minutes is None:
        return False
    state = record.state
    if record.status != "interviewing" or state is None or state.started_at is None:
        return False
    limit = timedelta(
        minutes=settings.interview_time_limit_minutes, seconds=settings.answer_grace_seconds
    )
    return now - state.started_at > limit


@router.get("/sessions/{session_id}", response_model=SessionView)
async def get_session(session_id: str, request: Request, deps: DepsDep) -> SessionView:
    """Trạng thái phiên; phiên quá trần 30 phút khi quay lại thì chuyển sang chấm điểm."""
    now = deps.clock()
    record = await authorize_session(request, session_id, sessions=deps.sessions, now=now)
    if _overdue(record, deps, now):
        record = await move_to_scoring(deps, record, now)
    return session_view(record, deps.settings)


async def _pending_question(record: SessionRecord) -> QuestionView:
    """Câu đang chờ của phiên `interviewing`; không có thì phiên đang ở trạng thái bất thường."""
    waiting = pending_turn(record.state)
    if waiting is None:
        raise SessionConflictError("Phiên không có câu hỏi đang chờ.")
    return question_view(waiting, record.technical_language, record.hr_language)


@router.post("/sessions/{session_id}/start", response_model=QuestionView)
async def start_session(session_id: str, request: Request, deps: DepsDep) -> QuestionView:
    """Bắt đầu bằng câu seed giai đoạn 1; gọi lại khi đang phỏng vấn thì trả câu đang chờ."""
    now = deps.clock()
    record = await authorize_session(request, session_id, sessions=deps.sessions, now=now)
    if record.status == "interviewing":
        return await _pending_question(record)
    if record.status != "ready" or record.plan is None:
        raise SessionConflictError(_NOT_READY_MESSAGE)
    initial = IsolatedInterviewSessionState.from_plan(session_id, record.plan)
    interviewer = resolve_interviewer(
        deps,
        user_key=read_api_key_header(request, LLM_KEY_HEADER, enabled=deps.settings.byok_enabled),
        record=record,
    )
    step = interviewer.start(initial, record.plan, now=now)
    if step.question_turn is None:
        raise SessionConflictError(_NOT_READY_MESSAGE)
    try:
        await deps.sessions.update(
            session_id,
            expected_version=record.version,
            now=now,
            expires_at=session_expiry(deps.settings, now),
            status="interviewing",
            state=step.state,
        )
    except SessionConflictError as exc:
        if exc.code != "concurrent_update":
            raise
        # Một request start khác thắng: trả câu đang chờ của bản mới nhất.
        fresh = await deps.sessions.get(session_id, now=now)
        if fresh is None or fresh.status != "interviewing":
            raise
        return await _pending_question(fresh)
    return question_view(step.question_turn, record.technical_language, record.hr_language)


@router.post("/sessions/{session_id}/finish", response_model=StatusResponse, status_code=202)
async def finish_session(session_id: str, request: Request, deps: DepsDep) -> StatusResponse:
    """Kết thúc sớm và chuyển sang chấm điểm; gọi lại khi đã `scoring`/`done` thì trả nguyên."""
    now = deps.clock()
    record = await authorize_session(request, session_id, sessions=deps.sessions, now=now)
    if record.status == "interviewing":
        record = await move_to_scoring(deps, record, now)
    elif record.status not in ("scoring", "done"):
        raise SessionConflictError(_NOT_READY_MESSAGE)
    return StatusResponse(session_id=session_id, status=record.status)


@router.delete("/sessions/{session_id}", response_model=StatusResponse, status_code=202)
async def delete_session(
    session_id: str,
    request: Request,
    response: Response,
    deps: DepsDep,
) -> StatusResponse:
    """Xóa phiên ngay; job `purge` sẽ xóa rubric ở database sealed."""
    now = deps.clock()
    await authorize_session(request, session_id, sessions=deps.sessions, now=now)
    job = JobRequest(kind="purge", session_id=session_id)
    await deps.sessions.delete(session_id, job=job)
    await notify_safely(deps, job)
    clear_session_cookie(response, secure=deps.settings.cookie_secure)
    return StatusResponse(session_id=session_id, status="deleted")
