"""Test hợp đồng cho SessionStore, TaskQueue và kiểm tra adapter InMemory của P1."""

from __future__ import annotations

import asyncio
from dataclasses import fields
from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest
from pydantic import ValidationError

from src.adapters.memory_stores import InMemorySessionStore, InMemoryTaskQueue
from src.core.config import Settings
from src.core.errors import AppError, SessionConflictError, SessionNotFoundError, StorageError
from src.ports.session_store import (
    ACTIVE_STATUSES,
    FeedbackRecord,
    RuntimeConfig,
    SessionRecord,
    SessionStatus,
    SessionStore,
)
from src.ports.task_queue import Job, JobRequest, TaskQueue
from src.schemas.public import (
    CandidateInput,
    InterviewTurn,
    IsolatedInterviewSessionState,
    JdCoverageEntry,
    JdRequirement,
    Language,
    PublicInterviewPlan,
    StageGoal,
    StagePlan,
    TermCorrection,
    TopicProgress,
    TopicPublic,
)
from src.schemas.report import (
    EvaluationReport,
    GroupScore,
    JdMatchEntry,
    ProductThinkingCriterionResult,
    ProductThinkingReport,
    ReportVersions,
    StyleReport,
    TopicReport,
)

BASE_NOW = datetime(2026, 12, 2, 10, 0, 0, tzinfo=UTC)
DEFAULT_TTL = timedelta(hours=24)
DUMMY_TOKEN_HASH = "a" * 64


def make_session_id(prefix: str = "sess") -> str:
    """Sinh session_id ngẫu nhiên hợp lệ theo mẫu SESSION_ID_PATTERN."""
    return f"{prefix}_{uuid4().hex[:12]}"


def make_candidate_input(
    *,
    technical_language: Language = "vi",
    hr_language: Language = "en",
) -> CandidateInput:
    """Tạo CandidateInput giả đã ẩn PII, đủ độ dài tối thiểu theo schema."""
    return CandidateInput(
        jd_text=(
            "Tuyển dụng AI Engineer Intern có kiến thức về PyTorch, RAG, "
            "đánh giá mô hình và phòng tránh rò rỉ dữ liệu trong pipeline."
        ),
        skills=["PyTorch", "RAG"],
        cv_projects=[
            "Em xây dựng hệ thống phân loại văn bản và hỏi đáp tài liệu bằng "
            "PyTorch kết hợp truy xuất vector và BM25 để phục vụ tra cứu nội bộ."
        ],
        technical_language=technical_language,
        hr_language=hr_language,
    )


def make_public_plan(
    *,
    technical_language: Language = "vi",
    hr_language: Language = "en",
) -> PublicInterviewPlan:
    """Tạo PublicInterviewPlan giả đầy đủ 6 giai đoạn và 1 chủ đề kỹ thuật."""
    return PublicInterviewPlan(
        technical_language=technical_language,
        hr_language=hr_language,
        jd_requirements=[
            JdRequirement(
                id="R1",
                summary="Hiểu rõ phòng tránh rò rỉ dữ liệu khi chia tập dữ liệu.",
                evidence="Dự án có bước tách tập train và test rõ ràng.",
                topic="ML_Fundamentals",
                difficulty_tier="fundamental",
                importance="must",
                evidenced_in_profile=True,
            )
        ],
        stage_plan=StagePlan(
            goals=[
                StageGoal(
                    stage="intro_project",
                    objective="Giới thiệu bản thân và tổng quan dự án.",
                    seed_question="Could you introduce yourself and describe your main AI project?",
                ),
                StageGoal(
                    stage="project_deep_dive",
                    objective="Đào sâu thiết kế pipeline dữ liệu của dự án.",
                ),
                StageGoal(
                    stage="skills",
                    objective="Kiểm tra kỹ năng PyTorch đã khai báo.",
                    seed_question="Trong PyTorch bạn xử lý mất cân bằng dữ liệu như thế nào?",
                ),
                StageGoal(
                    stage="technical",
                    objective="Đánh giá kiến thức nền tảng về data leakage.",
                ),
                StageGoal(
                    stage="jd_gap",
                    objective="Kiểm tra phần yêu cầu JD chưa được làm rõ.",
                ),
                StageGoal(
                    stage="scenario",
                    objective="Đánh giá khả năng xử lý sự cố ngoài thực tế.",
                    seed_question="Khi độ chính xác trên production giảm đột ngột, bạn làm gì?",
                ),
            ],
            projects=["Pipeline phân loại văn bản dùng PyTorch"],
            skills=["PyTorch", "RAG"],
        ),
        topics=[
            TopicPublic(
                topic_id="T1",
                name="Phòng tránh rò rỉ dữ liệu",
                stage="technical",
                difficulty_tier="fundamental",
                jd_requirement_ids=["R1"],
                seed_question="Data leakage là gì và bạn phòng tránh bằng cách nào?",
                probe_hints=["Hỏi rõ thời điểm fit scaler so với bước chia train/test."],
            )
        ],
        glossary=["PyTorch", "BM25"],
    )


def make_session_record(
    session_id: str,
    *,
    status: SessionStatus = "planning",
    technical_language: Language = "vi",
    hr_language: Language = "en",
    now: datetime = BASE_NOW,
    ttl: timedelta = DEFAULT_TTL,
    plan: PublicInterviewPlan | None = None,
    state: IsolatedInterviewSessionState | None = None,
    last_activity_at: datetime | None = None,
    expires_at: datetime | None = None,
    failure_code: str | None = None,
) -> SessionRecord:
    """Tạo SessionRecord giả dùng chung cho các test hợp đồng."""
    return SessionRecord(
        session_id=session_id,
        status=status,
        token_hash=DUMMY_TOKEN_HASH,
        technical_language=technical_language,
        hr_language=hr_language,
        consent_at=now,
        candidate=make_candidate_input(
            technical_language=technical_language, hr_language=hr_language
        ),
        plan=plan,
        state=state,
        failure_code=failure_code,
        feedback_submitted=False,
        version=0,
        created_at=now,
        last_activity_at=last_activity_at or now,
        expires_at=expires_at or (now + ttl),
    )


def make_state_with_three_turns(
    session_id: str,
    plan: PublicInterviewPlan,
    *,
    now: datetime = BASE_NOW,
) -> IsolatedInterviewSessionState:
    """Tạo state gồm 3 lượt: 1 main đã trả lời, 1 probe đã trả lời, 1 main đang chờ."""
    turns = [
        InterviewTurn(
            turn_id="turn_1",
            stage="technical",
            topic_id="T1",
            kind="main",
            main_question_index=1,
            probe_type=None,
            question="Data leakage là gì và bạn phòng tránh thế nào?",
            answer_raw="Em luôn tách train test trước khi fit bộ chuẩn hóa.",
            answer_cleaned=None,
            term_corrections=[TermCorrection(original="data leak", corrected="data leakage")],
            jd_requirement_ids_answered=["R1"],
            asked_at=now,
            answered_at=now + timedelta(seconds=30),
        ),
        InterviewTurn(
            turn_id="turn_2",
            stage="technical",
            topic_id="T1",
            kind="probe",
            main_question_index=1,
            probe_type="fundamental_drill_down",
            question="Nếu dùng cross-validation thì bước chọn đặc trưng đặt ở đâu?",
            answer_raw="Em đặt chọn đặc trưng bên trong từng fold của cross-validation.",
            answer_cleaned="Em đặt bước chọn đặc trưng bên trong từng fold.",
            term_corrections=[],
            jd_requirement_ids_answered=[],
            asked_at=now + timedelta(seconds=35),
            answered_at=now + timedelta(seconds=60),
        ),
        InterviewTurn(
            turn_id="turn_3",
            stage="scenario",
            topic_id=None,
            kind="main",
            main_question_index=2,
            probe_type=None,
            question="Khi độ chính xác trên production giảm đột ngột, bạn làm gì?",
            answer_raw=None,
            answer_cleaned=None,
            term_corrections=[],
            jd_requirement_ids_answered=[],
            asked_at=now + timedelta(seconds=65),
            answered_at=None,
        ),
    ]
    return IsolatedInterviewSessionState(
        session_id=session_id,
        technical_language=plan.technical_language,
        hr_language=plan.hr_language,
        current_stage="scenario",
        started_at=now,
        turns=turns,
        topic_progress=[TopicProgress(topic_id="T1", status="solid")],
        jd_coverage=[JdCoverageEntry(jd_requirement_id="R1", answered_turn_ids=["turn_1"])],
    )


def make_evaluation_report(session_id: str) -> EvaluationReport:
    """Tạo EvaluationReport giả hợp lệ theo toàn bộ validator của schema báo cáo."""
    return EvaluationReport(
        session_id=session_id,
        language="vi",
        overall_score=8.0,
        group_scores=[
            GroupScore(
                group="project",
                nominal_weight=0.30,
                effective_weight=0.0,
                score=None,
                topic_ids=[],
            ),
            GroupScore(
                group="skills_technical",
                nominal_weight=0.40,
                effective_weight=1.0,
                score=8.0,
                topic_ids=["T1"],
            ),
            GroupScore(
                group="jd_gap",
                nominal_weight=0.15,
                effective_weight=0.0,
                score=None,
                topic_ids=[],
            ),
            GroupScore(
                group="scenario",
                nominal_weight=0.15,
                effective_weight=0.0,
                score=None,
                topic_ids=[],
            ),
        ],
        topics=[
            TopicReport(
                topic_id="T1",
                name="Phòng tránh rò rỉ dữ liệu",
                stage="technical",
                group="skills_technical",
                status="scored",
                provenance="generated",
                score=8.0,
                capped_by_critical=False,
                matched_keys=["Tách tập train trước khi fit bộ chuẩn hóa."],
                missed_key_count=1,
                triggered_traps=[],
                suspected_stt_errors=[],
            )
        ],
        jd_match=[
            JdMatchEntry(
                jd_requirement_id="R1",
                summary="Hiểu rõ phòng tránh rò rỉ dữ liệu khi chia tập dữ liệu.",
                importance="must",
                status="strong",
                topic_ids=["T1"],
                score=8.0,
            )
        ],
        strengths=["Nắm vững nguyên tắc tách tập train và test trước khi chuẩn hóa."],
        weaknesses=["Cần trình bày thêm ví dụ về kiểm tra phân phối dữ liệu."],
        improvement_plan=["Ôn tập thêm quy trình lồng cross-validation khi chọn đặc trưng."],
        product_thinking=ProductThinkingReport(
            criteria=[
                ProductThinkingCriterionResult(
                    criterion="Xác định chỉ số đánh giá gắn với mục tiêu sản phẩm.",
                    observed=False,
                    turn_id=None,
                    evidence_quote=None,
                )
            ],
            observed_count=0,
            summary="Ứng viên chưa đề cập nhiều tới góc độ sản phẩm trong câu trả lời.",
        ),
        style=StyleReport(
            feedback=["Trả lời ngắn gọn và đi thẳng vào trọng tâm kỹ thuật."],
            star_rewrites=[],
        ),
        disclaimer="Kết quả mang tính luyện tập, không bảo đảm kết quả tuyển dụng thực tế.",
        versions=ReportVersions(
            prompts={"evaluator": "v1"},
            models={"agent1": "fake-model"},
            bank_version="v1",
        ),
    )


def make_feedback_record(now: datetime = BASE_NOW) -> FeedbackRecord:
    """Tạo FeedbackRecord giả (không chứa session_id)."""
    return FeedbackRecord(
        rating=5,
        comment="Trải nghiệm luyện phỏng vấn mạch lạc.",
        versions={"evaluator": "v1", "bank_version": "v1"},
        created_at=now,
        expires_at=now + timedelta(days=90),
    )


def _make_memory_pair(*, max_attempts: int = 3) -> tuple[InMemorySessionStore, InMemoryTaskQueue]:
    """Khởi tạo cặp InMemoryTaskQueue và InMemorySessionStore dùng cho unit test."""
    queue = InMemoryTaskQueue(max_attempts=max_attempts)
    store = InMemorySessionStore(queue, job_ttl=DEFAULT_TTL)
    return store, queue


# --- Các hàm kiểm tra hợp đồng dùng chung cho InMemory và PostgreSQL ---


async def check_create_get_and_conflict(store: SessionStore, queue: TaskQueue) -> None:
    """create rồi get trả bản ghi bằng hệt, có đúng 1 job plan và chặn trùng session_id."""
    sid = make_session_id("create")
    record = make_session_record(sid, now=BASE_NOW)
    plan_job = JobRequest(kind="plan", session_id=sid)

    await store.create(record, job=plan_job)
    loaded = await store.get(sid, now=BASE_NOW + timedelta(seconds=1))
    assert loaded == record
    assert loaded is not None
    assert loaded.version == 0

    duplicate_added = await queue.enqueue(plan_job, now=BASE_NOW, expires_at=BASE_NOW + DEFAULT_TTL)
    assert duplicate_added is False

    claimed = await queue.claim(worker_id="w1", now=BASE_NOW)
    assert claimed is not None
    assert claimed.kind == "plan"
    assert claimed.session_id == sid
    assert claimed.attempts == 1
    assert await queue.claim(worker_id="w2", now=BASE_NOW) is None

    with pytest.raises(SessionConflictError):
        await store.create(record, job=plan_job)


async def check_update_optimistic_lock_and_not_found(store: SessionStore, queue: TaskQueue) -> None:
    """update đúng version tăng version; sai version hoặc thiếu phiên đều raise và không ghi job."""
    sid = make_session_id("upd")
    await store.create(
        make_session_record(sid, now=BASE_NOW),
        job=JobRequest(kind="plan", session_id=sid),
    )
    plan = make_public_plan()
    t1 = BASE_NOW + timedelta(minutes=1)
    updated = await store.update(
        sid,
        expected_version=0,
        now=t1,
        expires_at=t1 + DEFAULT_TTL,
        status="ready",
        plan=plan,
    )
    assert updated.version == 1
    assert updated.status == "ready"
    assert updated.plan == plan
    assert updated.last_activity_at == t1
    assert updated.expires_at == t1 + DEFAULT_TTL

    # Truyền None ở các trường cập nhật phải giữ nguyên giá trị cũ.
    t2 = BASE_NOW + timedelta(minutes=2)
    kept = await store.update(
        sid,
        expected_version=1,
        now=t2,
        expires_at=t2 + DEFAULT_TTL,
        status="interviewing",
    )
    assert kept.version == 2
    assert kept.plan == plan
    assert kept.last_activity_at == t2

    # Xóa sạch job plan ban đầu để kiểm chứng khi lỗi update không phát sinh job score.
    claimed_plan = await queue.claim(worker_id="w1", now=t2)
    assert claimed_plan is not None
    await queue.complete(claimed_plan.job_id)

    score_job = JobRequest(kind="score", session_id=sid)
    with pytest.raises(SessionConflictError) as exc_info:
        await store.update(
            sid,
            expected_version=1,
            now=t2,
            expires_at=t2 + DEFAULT_TTL,
            status="scoring",
            job=score_job,
        )
    assert exc_info.value.code == "concurrent_update"
    assert await queue.claim(worker_id="w1", now=t2) is None

    loaded = await store.get(sid, now=t2)
    assert loaded is not None
    assert loaded.version == 2
    assert loaded.status == "interviewing"

    missing_sid = make_session_id("missing")
    with pytest.raises(SessionNotFoundError):
        await store.update(
            missing_sid,
            expected_version=0,
            now=t2,
            expires_at=t2 + DEFAULT_TTL,
            status="scoring",
            job=JobRequest(kind="score", session_id=missing_sid),
        )
    assert await queue.claim(worker_id="w1", now=t2) is None


async def check_turns_round_trip(store: SessionStore, queue: TaskQueue) -> None:
    """Lưu và đọc lại state gồm 3 lượt (main, probe, main đang chờ) khớp tuyệt đối."""
    _ = queue
    sid = make_session_id("turns")
    plan = make_public_plan()
    state = make_state_with_three_turns(sid, plan, now=BASE_NOW)
    record = make_session_record(sid, status="ready", plan=plan, state=None, now=BASE_NOW)
    await store.create(record, job=JobRequest(kind="plan", session_id=sid))

    saved = await store.update(
        sid,
        expected_version=0,
        now=BASE_NOW + timedelta(minutes=2),
        expires_at=BASE_NOW + DEFAULT_TTL,
        status="interviewing",
        state=state,
    )
    assert saved.state == state

    loaded = await store.get(sid, now=BASE_NOW + timedelta(minutes=3))
    assert loaded is not None
    assert loaded.state == state

    # Cập nhật lượt 3 đã trả lời và thêm lượt 4 hỏi xoáy đang chờ để kiểm upsert turns.
    next_turns = list(state.turns)
    next_turns[2] = next_turns[2].model_copy(
        update={
            "answer_raw": "Em kiểm tra dữ liệu đầu vào và so sánh với baseline.",
            "answered_at": BASE_NOW + timedelta(seconds=95),
        }
    )
    next_turns.append(
        InterviewTurn(
            turn_id="turn_4",
            stage="scenario",
            topic_id=None,
            kind="probe",
            main_question_index=2,
            probe_type="practical_scenario_check",
            question="Nếu phát hiện data drift thì bước rollback xử lý thế nào?",
            asked_at=BASE_NOW + timedelta(seconds=100),
        )
    )
    next_state = state.model_copy(update={"turns": next_turns})
    await store.update(
        sid,
        expected_version=saved.version,
        now=BASE_NOW + timedelta(minutes=4),
        expires_at=BASE_NOW + DEFAULT_TTL,
        state=next_state,
    )
    reloaded = await store.get(sid, now=BASE_NOW + timedelta(minutes=4))
    assert reloaded is not None
    assert reloaded.state == next_state


async def check_get_and_get_report_return_none_when_expired(
    store: SessionStore, queue: TaskQueue
) -> None:
    """get và get_report trả None khi expires_at <= now hoặc phiên không tồn tại."""
    _ = queue
    sid = make_session_id("exp")
    exp_time = BASE_NOW + timedelta(hours=1)
    plan = make_public_plan()
    await store.create(
        make_session_record(sid, status="scoring", plan=plan, now=BASE_NOW, expires_at=exp_time),
        job=JobRequest(kind="plan", session_id=sid),
    )
    report = make_evaluation_report(sid)
    await store.complete_with_report(
        sid,
        report,
        expected_version=0,
        now=BASE_NOW + timedelta(minutes=10),
        expires_at=exp_time,
    )

    assert await store.get(sid, now=exp_time - timedelta(seconds=1)) is not None
    assert await store.get_report(sid, now=exp_time - timedelta(seconds=1)) == report

    # Tại đúng mốc expires_at == now và sau mốc đó đều phải coi là hết hạn.
    assert await store.get(sid, now=exp_time) is None
    assert await store.get_report(sid, now=exp_time) is None
    assert await store.get(sid, now=exp_time + timedelta(seconds=1)) is None
    assert await store.get_report(sid, now=exp_time + timedelta(seconds=1)) is None

    unknown = make_session_id("unknown")
    assert await store.get(unknown, now=BASE_NOW) is None
    assert await store.get_report(unknown, now=BASE_NOW) is None


# Bản mã giả (store không giải mã): kiểm cột `llm_api_key_enc` bị xóa khi phiên done/failed.
_FAKE_KEY_ENC = "v1:contract-test-ciphertext"


async def check_mark_failed(store: SessionStore, queue: TaskQueue) -> None:
    """mark_failed chỉ đổi trạng thái khi from_status khớp và trả bool tương ứng."""
    _ = queue
    sid = make_session_id("fail")
    await store.create(
        make_session_record(sid, status="planning", now=BASE_NOW).model_copy(
            update={"llm_api_key_enc": _FAKE_KEY_ENC}
        ),
        job=JobRequest(kind="plan", session_id=sid),
    )

    wrong_status = await store.mark_failed(
        sid, from_status="scoring", failure_code="rubric_missing", now=BASE_NOW
    )
    assert wrong_status is False
    unchanged = await store.get(sid, now=BASE_NOW)
    assert unchanged is not None
    assert unchanged.status == "planning"
    assert unchanged.failure_code is None
    # Bản mã khóa BYOK đi qua create/get nguyên vẹn (cột của migration 004).
    assert unchanged.llm_api_key_enc == _FAKE_KEY_ENC

    matched = await store.mark_failed(
        sid, from_status="planning", failure_code="provider_failed", now=BASE_NOW
    )
    assert matched is True
    failed_record = await store.get(sid, now=BASE_NOW)
    assert failed_record is not None
    assert failed_record.status == "failed"
    assert failed_record.failure_code == "provider_failed"
    assert failed_record.llm_api_key_enc is None

    second_call = await store.mark_failed(
        sid, from_status="planning", failure_code="other_code", now=BASE_NOW
    )
    assert second_call is False

    missing_call = await store.mark_failed(
        make_session_id("missing"),
        from_status="planning",
        failure_code="provider_failed",
        now=BASE_NOW,
    )
    assert missing_call is False


async def check_complete_with_report(store: SessionStore, queue: TaskQueue) -> None:
    """complete_with_report ghi báo cáo, đổi sang done và kiểm tra khóa lạc quan."""
    _ = queue
    sid = make_session_id("rpt")
    plan = make_public_plan()
    state = make_state_with_three_turns(sid, plan, now=BASE_NOW)
    await store.create(
        make_session_record(sid, status="scoring", plan=plan, state=state, now=BASE_NOW).model_copy(
            update={"llm_api_key_enc": _FAKE_KEY_ENC}
        ),
        job=JobRequest(kind="score", session_id=sid),
    )
    assert await store.get_report(sid, now=BASE_NOW) is None

    report = make_evaluation_report(sid)
    new_exp = BASE_NOW + timedelta(hours=48)
    t_done = BASE_NOW + timedelta(minutes=5)

    with pytest.raises(SessionConflictError) as exc_info:
        await store.complete_with_report(
            sid, report, expected_version=99, now=t_done, expires_at=new_exp
        )
    assert exc_info.value.code == "concurrent_update"
    assert await store.get_report(sid, now=t_done) is None

    with pytest.raises(SessionNotFoundError):
        await store.complete_with_report(
            make_session_id("missing"),
            report,
            expected_version=0,
            now=t_done,
            expires_at=new_exp,
        )

    await store.complete_with_report(
        sid, report, expected_version=0, now=t_done, expires_at=new_exp
    )
    loaded = await store.get(sid, now=t_done)
    assert loaded is not None
    assert loaded.status == "done"
    assert loaded.version == 1
    assert loaded.last_activity_at == t_done
    assert loaded.expires_at == new_exp
    assert loaded.llm_api_key_enc is None
    assert await store.get_report(sid, now=t_done) == report


async def check_delete_with_purge_job(store: SessionStore, queue: TaskQueue) -> None:
    """delete xóa phiên/lượt/báo cáo và vẫn thêm job purge kể cả khi phiên không tồn tại."""
    sid = make_session_id("del")
    plan = make_public_plan()
    state = make_state_with_three_turns(sid, plan, now=BASE_NOW)
    await store.create(
        make_session_record(sid, status="scoring", plan=plan, state=state, now=BASE_NOW),
        job=JobRequest(kind="score", session_id=sid),
    )
    await store.complete_with_report(
        sid,
        make_evaluation_report(sid),
        expected_version=0,
        now=BASE_NOW + timedelta(minutes=1),
        expires_at=BASE_NOW + DEFAULT_TTL,
    )
    old_job = await queue.claim(worker_id="w1", now=BASE_NOW)
    assert old_job is not None
    await queue.complete(old_job.job_id)

    deleted = await store.delete(sid, job=JobRequest(kind="purge", session_id=sid))
    assert deleted is True
    assert await store.get(sid, now=BASE_NOW) is None
    assert await store.get_report(sid, now=BASE_NOW) is None

    purge_job = await queue.claim(worker_id="w1", now=BASE_NOW)
    assert purge_job is not None
    assert purge_job.kind == "purge"
    assert purge_job.session_id == sid
    await queue.complete(purge_job.job_id)

    missing_sid = make_session_id("missing")
    deleted_missing = await store.delete(
        missing_sid, job=JobRequest(kind="purge", session_id=missing_sid)
    )
    assert deleted_missing is False
    purge_missing = await queue.claim(worker_id="w1", now=BASE_NOW)
    assert purge_missing is not None
    assert purge_missing.kind == "purge"
    assert purge_missing.session_id == missing_sid

    assert await store.delete(make_session_id("none"), job=None) is False


async def check_count_active(store: SessionStore, queue: TaskQueue) -> None:
    """count_active chỉ đếm planning/ready/interviewing có last_activity_at >= active_since."""
    _ = queue
    assert frozenset({"planning", "ready", "interviewing"}) == ACTIVE_STATUSES
    cutoff = BASE_NOW - timedelta(minutes=15)

    active_records = [
        make_session_record(
            make_session_id("act_plan"), status="planning", last_activity_at=cutoff
        ),
        make_session_record(
            make_session_id("act_ready"),
            status="ready",
            last_activity_at=BASE_NOW - timedelta(minutes=5),
        ),
        make_session_record(
            make_session_id("act_int"), status="interviewing", last_activity_at=BASE_NOW
        ),
    ]
    inactive_records = [
        make_session_record(
            make_session_id("stale_int"),
            status="interviewing",
            last_activity_at=cutoff - timedelta(seconds=1),
        ),
        make_session_record(
            make_session_id("scoring"), status="scoring", last_activity_at=BASE_NOW
        ),
        make_session_record(make_session_id("done"), status="done", last_activity_at=BASE_NOW),
        make_session_record(make_session_id("failed"), status="failed", last_activity_at=BASE_NOW),
    ]
    for item in active_records + inactive_records:
        await store.create(item, job=JobRequest(kind="plan", session_id=item.session_id))

    assert await store.count_active(active_since=cutoff) == 3


async def check_increment_rate_limit(store: SessionStore, queue: TaskQueue) -> None:
    """increment_rate_limit tăng bộ đếm độc lập theo từng bucket."""
    _ = queue
    bucket_a = f"bucket_{uuid4().hex[:8]}_2026120210"
    bucket_b = f"bucket_{uuid4().hex[:8]}_2026120210"
    exp = BASE_NOW + timedelta(hours=2)

    assert await store.increment_rate_limit(bucket_a, expires_at=exp) == 1
    assert await store.increment_rate_limit(bucket_a, expires_at=exp) == 2
    assert await store.increment_rate_limit(bucket_a, expires_at=exp) == 3
    assert await store.increment_rate_limit(bucket_b, expires_at=exp) == 1


async def check_release_rate_limit(store: SessionStore, queue: TaskQueue) -> None:
    """release_rate_limit giảm bộ đếm đi 1, không xuống dưới 0 và bỏ qua bucket chưa có."""
    _ = queue
    bucket_a = f"bucket_{uuid4().hex[:8]}_2026120210"
    bucket_b = f"bucket_{uuid4().hex[:8]}_2026120210"
    missing_bucket = f"missing_{uuid4().hex[:8]}_2026120210"
    exp = BASE_NOW + timedelta(hours=2)

    # Bucket chưa tồn tại: release không lỗi và lần tăng kế tiếp vẫn trả 1.
    await store.release_rate_limit(missing_bucket)
    assert await store.increment_rate_limit(missing_bucket, expires_at=exp) == 1

    # Tăng 2 lần rồi release 1 lần -> lần tăng kế tiếp trả 2; bucket khác không bị ảnh hưởng.
    assert await store.increment_rate_limit(bucket_a, expires_at=exp) == 1
    assert await store.increment_rate_limit(bucket_a, expires_at=exp) == 2
    assert await store.increment_rate_limit(bucket_b, expires_at=exp) == 1
    await store.release_rate_limit(bucket_a)
    assert await store.increment_rate_limit(bucket_a, expires_at=exp) == 2
    assert await store.increment_rate_limit(bucket_b, expires_at=exp) == 2

    # Release nhiều lần hơn số đếm hiện tại không xuống dưới 0 -> lần tăng kế tiếp trả 1.
    for _ in range(5):
        await store.release_rate_limit(bucket_a)
    assert await store.increment_rate_limit(bucket_a, expires_at=exp) == 1


async def check_add_feedback(store: SessionStore, queue: TaskQueue) -> None:
    """add_feedback chỉ cho phép gửi một lần mỗi phiên và kiểm tra khóa lạc quan."""
    _ = queue
    assert "session_id" not in FeedbackRecord.model_fields
    sid = make_session_id("fb")
    await store.create(
        make_session_record(sid, status="done", now=BASE_NOW),
        job=JobRequest(kind="score", session_id=sid),
    )
    feedback = make_feedback_record(now=BASE_NOW)

    with pytest.raises(SessionConflictError) as wrong_ver:
        await store.add_feedback(sid, feedback, expected_version=99, now=BASE_NOW)
    assert wrong_ver.value.code == "concurrent_update"

    with pytest.raises(SessionNotFoundError):
        await store.add_feedback(
            make_session_id("missing"), feedback, expected_version=0, now=BASE_NOW
        )

    await store.add_feedback(sid, feedback, expected_version=0, now=BASE_NOW)
    loaded = await store.get(sid, now=BASE_NOW)
    assert loaded is not None
    assert loaded.feedback_submitted is True
    assert loaded.version == 1

    with pytest.raises(SessionConflictError) as dup_exc:
        await store.add_feedback(sid, feedback, expected_version=1, now=BASE_NOW)
    assert dup_exc.value.code == "feedback_already_sent"


async def check_purge_expired(store: SessionStore, queue: TaskQueue) -> None:
    """purge_expired xóa đúng dữ liệu hết hạn và giữ lại dữ liệu còn hạn."""
    expired_sid = make_session_id("purge_old")
    fresh_sid = make_session_id("purge_new")
    expired_at = BASE_NOW - timedelta(minutes=1)
    fresh_at = BASE_NOW + timedelta(hours=10)

    await store.create(
        make_session_record(expired_sid, now=BASE_NOW - timedelta(hours=2), expires_at=expired_at),
        job=JobRequest(kind="plan", session_id=expired_sid),
    )
    await store.create(
        make_session_record(fresh_sid, now=BASE_NOW, expires_at=fresh_at),
        job=JobRequest(kind="plan", session_id=fresh_sid),
    )
    await queue.enqueue(
        JobRequest(kind="score", session_id=expired_sid),
        now=BASE_NOW - timedelta(hours=2),
        expires_at=expired_at,
    )
    await store.increment_rate_limit(f"rl_{uuid4().hex[:8]}", expires_at=expired_at)

    purged = await store.purge_expired(now=BASE_NOW)
    assert purged is not None
    assert purged >= 1

    assert await store.existing_session_ids([expired_sid, fresh_sid]) == {fresh_sid}
    assert await store.get(fresh_sid, now=BASE_NOW) is not None


async def check_existing_session_ids(store: SessionStore, queue: TaskQueue) -> None:
    """existing_session_ids trả tập các session_id thực sự đang tồn tại."""
    _ = queue
    sid_a = make_session_id("exist_a")
    sid_b = make_session_id("exist_b")
    await store.create(
        make_session_record(sid_a, now=BASE_NOW),
        job=JobRequest(kind="plan", session_id=sid_a),
    )

    assert await store.existing_session_ids([sid_a, sid_b]) == {sid_a}
    assert await store.existing_session_ids([]) == set()


async def check_hr_language_round_trip(store: SessionStore, queue: TaskQueue) -> None:
    """create/update/get bảo toàn hr_language ('vi' và mặc định 'en') ở SessionRecord."""
    _ = queue
    sid_vi = make_session_id("hr_vi")
    rec_vi = make_session_record(sid_vi, hr_language="vi", now=BASE_NOW)
    await store.create(rec_vi, job=JobRequest(kind="plan", session_id=sid_vi))

    loaded_vi = await store.get(sid_vi, now=BASE_NOW + timedelta(seconds=1))
    assert loaded_vi is not None
    assert loaded_vi.hr_language == "vi"
    assert loaded_vi.candidate.hr_language == "vi"

    plan_vi = make_public_plan(hr_language="vi")
    state_vi = IsolatedInterviewSessionState.from_plan(sid_vi, plan_vi)
    await store.update(
        sid_vi,
        expected_version=loaded_vi.version,
        now=BASE_NOW + timedelta(minutes=1),
        expires_at=BASE_NOW + DEFAULT_TTL,
        status="ready",
        plan=plan_vi,
        state=state_vi,
    )
    reloaded_vi = await store.get(sid_vi, now=BASE_NOW + timedelta(minutes=2))
    assert reloaded_vi is not None
    assert reloaded_vi.hr_language == "vi"
    assert reloaded_vi.plan is not None and reloaded_vi.plan.hr_language == "vi"
    assert reloaded_vi.state is not None and reloaded_vi.state.hr_language == "vi"

    sid_en = make_session_id("hr_en")
    await store.create(make_session_record(sid_en, now=BASE_NOW), job=JobRequest("plan", sid_en))
    loaded_en = await store.get(sid_en, now=BASE_NOW + timedelta(seconds=1))
    assert loaded_en is not None
    assert loaded_en.hr_language == "en"


async def check_task_queue_lifecycle(store: SessionStore, queue: TaskQueue) -> None:
    """Kiểm đầy đủ enqueue dedupe, claim theo run_after, retry_later, fail, requeue_stale."""
    _ = store
    assert await queue.claim(worker_id="w0", now=BASE_NOW) is None

    sid_1 = make_session_id("q1")
    sid_2 = make_session_id("q2")
    sid_future = make_session_id("q3")

    job_late = JobRequest(kind="plan", session_id=sid_1)
    job_early = JobRequest(kind="score", session_id=sid_2)
    job_future = JobRequest(kind="purge", session_id=sid_future)

    assert await queue.enqueue(
        job_late, now=BASE_NOW + timedelta(seconds=10), expires_at=BASE_NOW + DEFAULT_TTL
    )
    assert not await queue.enqueue(job_late, now=BASE_NOW, expires_at=BASE_NOW + DEFAULT_TTL)
    assert await queue.enqueue(job_early, now=BASE_NOW, expires_at=BASE_NOW + DEFAULT_TTL)
    assert await queue.enqueue(
        job_future, now=BASE_NOW + timedelta(minutes=5), expires_at=BASE_NOW + DEFAULT_TTL
    )

    # Tại BASE_NOW + 15s, job_future chưa tới run_after; job_early chạy trước job_late.
    t_claim = BASE_NOW + timedelta(seconds=15)
    first = await queue.claim(worker_id="w1", now=t_claim)
    second = await queue.claim(worker_id="w2", now=t_claim)
    third = await queue.claim(worker_id="w3", now=t_claim)
    assert first is not None and first.session_id == sid_2 and first.attempts == 1
    assert second is not None and second.session_id == sid_1 and second.attempts == 1
    assert third is None
    assert first.job_id != second.job_id

    # retry_later đưa job về queued với run_after mới.
    retry_at = t_claim + timedelta(seconds=30)
    await queue.retry_later(first.job_id, run_after=retry_at, error_code="provider_timeout")
    assert await queue.claim(worker_id="w1", now=retry_at - timedelta(seconds=1)) is None

    retried = await queue.claim(worker_id="w1", now=retry_at)
    assert retried is not None
    assert retried.job_id == first.job_id
    assert retried.attempts == 2

    # fail thì không claim lại được.
    await queue.fail(retried.job_id, error_code="fatal_error")
    assert await queue.claim(worker_id="w1", now=retry_at + timedelta(seconds=1)) is None

    # second vẫn đang running từ t_claim; requeue_stale với locked_before > t_claim phải đặt lại.
    assert await queue.requeue_stale(locked_before=t_claim) == 0
    requeued = await queue.requeue_stale(locked_before=t_claim + timedelta(seconds=1))
    assert requeued == 1

    reclaimed = await queue.claim(worker_id="w2", now=retry_at + timedelta(seconds=2))
    assert reclaimed is not None
    assert reclaimed.job_id == second.job_id
    assert reclaimed.attempts == 2
    await queue.complete(reclaimed.job_id)

    # Sau khi qua mốc của job_future thì mới lấy được job_future.
    future_job = await queue.claim(worker_id="w1", now=BASE_NOW + timedelta(minutes=6))
    assert future_job is not None
    assert future_job.session_id == sid_future
    await queue.complete(future_job.job_id)


# --- Các test chạy trực tiếp với bản InMemory (không cần Docker) ---


@pytest.mark.parametrize(
    "contract_check",
    [
        check_create_get_and_conflict,
        check_update_optimistic_lock_and_not_found,
        check_turns_round_trip,
        check_get_and_get_report_return_none_when_expired,
        check_mark_failed,
        check_complete_with_report,
        check_delete_with_purge_job,
        check_count_active,
        check_increment_rate_limit,
        check_release_rate_limit,
        check_add_feedback,
        check_purge_expired,
        check_existing_session_ids,
        check_hr_language_round_trip,
        check_task_queue_lifecycle,
    ],
)
def test_in_memory_store_contract(contract_check: object) -> None:
    """Chạy toàn bộ bộ kiểm tra hợp đồng trên InMemorySessionStore và InMemoryTaskQueue."""
    store, queue = _make_memory_pair()

    async def _run() -> None:
        try:
            await contract_check(store, queue)  # type: ignore[operator]
        finally:
            await store.close()
            await queue.close()

    asyncio.run(_run())


def test_job_dataclass_has_no_content_fields() -> None:
    """Dataclass Job chỉ chứa id, kind, session_id và các bộ đếm; không chứa payload."""
    field_names = {item.name for item in fields(Job)}
    assert field_names == {"job_id", "kind", "session_id", "attempts", "max_attempts"}

    req = JobRequest(kind="plan", session_id="sess_01")
    assert req.dedupe_key == "plan:sess_01"


def test_in_memory_store_usable_across_multiple_asyncio_runs() -> None:
    """Cùng một InMemorySessionStore và InMemoryTaskQueue dùng được qua nhiều asyncio.run."""
    store, queue = _make_memory_pair()
    sid = make_session_id("loop")

    async def _step_create() -> None:
        await store.create(
            make_session_record(sid, now=BASE_NOW),
            job=JobRequest(kind="plan", session_id=sid),
        )

    async def _step_read_and_claim() -> tuple[SessionRecord | None, Job | None]:
        loaded = await store.get(sid, now=BASE_NOW + timedelta(seconds=5))
        claimed = await queue.claim(worker_id="w1", now=BASE_NOW + timedelta(seconds=5))
        return loaded, claimed

    asyncio.run(_step_create())
    loaded, claimed = asyncio.run(_step_read_and_claim())
    assert loaded is not None and loaded.session_id == sid
    assert claimed is not None and claimed.session_id == sid


def test_in_memory_store_runtime_config() -> None:
    """InMemorySessionStore trả None nếu không cấu hình và trả đúng RuntimeConfig nếu có."""
    queue = InMemoryTaskQueue(max_attempts=3)
    default_store = InMemorySessionStore(queue, job_ttl=DEFAULT_TTL)
    cfg = RuntimeConfig(
        accept_new_sessions=False,
        max_active_sessions=12,
        llm_fallback_enabled=True,
    )
    configured_store = InMemorySessionStore(queue, job_ttl=DEFAULT_TTL, runtime_config=cfg)

    async def _run() -> tuple[RuntimeConfig | None, RuntimeConfig | None]:
        return await default_store.get_runtime_config(), await configured_store.get_runtime_config()

    res_default, res_cfg = asyncio.run(_run())
    assert res_default is None
    assert res_cfg == cfg


def test_session_and_feedback_models_validation_and_rubric_isolation() -> None:
    """SessionRecord, RuntimeConfig, FeedbackRecord chặn extra và không chứa trường rubric."""
    forbidden = {
        "must_have_keys",
        "red_flags",
        "common_misconceptions_traps",
        "core_technical_truth",
        "rubric",
    }
    for model_cls in (SessionRecord, RuntimeConfig, FeedbackRecord):
        assert model_cls.model_config.get("extra") == "forbid"
        assert set(model_cls.model_fields).isdisjoint(forbidden)

    with pytest.raises(ValidationError):
        SessionRecord.model_validate(
            {
                **make_session_record(make_session_id()).model_dump(),
                "token_hash": "not-hex",
            }
        )

    with pytest.raises(ValidationError):
        SessionRecord.model_validate(
            {
                **make_session_record(make_session_id()).model_dump(),
                "hr_language": "fr",
            }
        )

    legacy_dump = make_session_record(make_session_id()).model_dump()
    legacy_dump.pop("hr_language")
    assert SessionRecord.model_validate(legacy_dump).hr_language == "en"

    with pytest.raises(ValidationError):
        FeedbackRecord.model_validate(
            {
                **make_feedback_record().model_dump(),
                "session_id": "sess_leak",
            }
        )


def test_storage_error_and_pool_settings_validation() -> None:
    """StorageError mang mã 503 storage_unavailable; Settings chặn min_size > max_size."""
    err = StorageError("Không thể truy cập dữ liệu phiên lúc này.")
    assert isinstance(err, AppError)
    assert err.code == "storage_unavailable"
    assert err.http_status == 503

    with pytest.raises(ValidationError):
        Settings(_env_file=None, db_pool_min_size=6, db_pool_max_size=5)

    valid = Settings(
        _env_file=None,
        db_pool_min_size=2,
        db_pool_max_size=10,
        worker_max_attempts=4,
    )
    assert valid.db_pool_min_size == 2
    assert valid.db_pool_max_size == 10
    assert valid.worker_max_attempts == 4
