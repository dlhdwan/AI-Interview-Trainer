"""Route báo cáo cuối buổi và phản hồi của người dùng."""

from datetime import timedelta

from fastapi import APIRouter, Depends, Request

from src.api.deps import DepsDep
from src.api.routes.common import require_origin
from src.api.schemas import FeedbackRequest, StatusResponse
from src.api.security import authorize_session
from src.core.errors import SessionConflictError
from src.intake.pipeline import redact_answer
from src.ports.session_store import FeedbackRecord
from src.schemas.report import EvaluationReport, ReportVersions

router = APIRouter(prefix="/api/v1", dependencies=[Depends(require_origin)])

_NOT_READY_MESSAGE = "Báo cáo chưa sẵn sàng."
_COMMENT_MAX = 500  # khớp FeedbackRecord.comment


def _flat_versions(versions: ReportVersions) -> dict[str, str]:
    """Làm phẳng phiên bản prompt, model và kho câu hỏi để lưu cùng phản hồi."""
    flat = {f"prompt.{name}": value for name, value in versions.prompts.items()}
    flat.update({f"model.{name}": value for name, value in versions.models.items()})
    flat["bank_version"] = versions.bank_version
    return flat


@router.get("/sessions/{session_id}/report", response_model=EvaluationReport)
async def get_report(session_id: str, request: Request, deps: DepsDep) -> EvaluationReport:
    """Báo cáo đánh giá; chỉ có khi phiên đã `done`."""
    now = deps.clock()
    record = await authorize_session(request, session_id, sessions=deps.sessions, now=now)
    report = (
        await deps.sessions.get_report(session_id, now=now) if record.status == "done" else None
    )
    if report is None:
        raise SessionConflictError(_NOT_READY_MESSAGE, code="report_not_ready")
    return report


@router.post("/sessions/{session_id}/feedback", response_model=StatusResponse, status_code=202)
async def post_feedback(
    session_id: str,
    payload: FeedbackRequest,
    request: Request,
    deps: DepsDep,
) -> StatusResponse:
    """Lưu đánh giá 1-5 sao kèm nhận xét (đã ẩn PII, không gắn ID phiên); mỗi phiên một lần."""
    now = deps.clock()
    record = await authorize_session(request, session_id, sessions=deps.sessions, now=now)
    if record.status != "done":
        raise SessionConflictError("Chỉ gửi phản hồi được sau khi có báo cáo.")
    if record.feedback_submitted:
        raise SessionConflictError("Bạn đã gửi phản hồi rồi.", code="feedback_already_sent")
    report = await deps.sessions.get_report(session_id, now=now)
    if report is None:
        raise SessionConflictError(_NOT_READY_MESSAGE, code="report_not_ready")
    comment = payload.comment.strip() if payload.comment else ""
    feedback = FeedbackRecord(
        rating=payload.rating,
        comment=redact_answer(comment, settings=deps.settings)[:_COMMENT_MAX] if comment else None,
        versions=_flat_versions(report.versions),
        created_at=now,
        expires_at=now + timedelta(days=deps.settings.feedback_ttl_days),
    )
    await deps.sessions.add_feedback(session_id, feedback, expected_version=record.version, now=now)
    return StatusResponse(session_id=session_id, status="done")
