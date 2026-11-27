"""Unit tests cho kiểm liêm chính STAR, Product Thinking và dựng `EvaluationReport`."""

import asyncio
from datetime import UTC, datetime, timedelta

import pytest
from pydantic import ValidationError

from src.adapters.fake_llm import FakeLLM
from src.agent1_evaluator.evaluation_schemas import (
    FeedbackDraft,
    ProductThinkingAssessmentDraft,
    ProductThinkingDraft,
    StarRegenOutput,
    StarRewriteDraft,
    StyleDraft,
)
from src.agent1_evaluator.llm_utils import UsageTally
from src.agent1_evaluator.prompts import EVALUATION_PROMPT_KEYS
from src.agent1_evaluator.report import (
    DISCLAIMER_EN,
    DISCLAIMER_VI,
    build_report,
    extract_numbers,
    extract_proper_nouns,
    integrity_violations,
    verify_product_thinking,
)
from src.agent1_evaluator.scoring import aggregate_scores, jd_match_map, topic_score
from src.core.config import Settings
from src.schemas.public import (
    InterviewTurn,
    JdRequirement,
    PublicInterviewPlan,
    StageGoal,
    StagePlan,
    TopicPublic,
    Transcript,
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
from src.schemas.sealed import (
    KeyVerdict,
    ProductThinkingRubric,
    RubricKey,
    RubricTrap,
    SealedRubric,
    TopicJudgement,
    TopicRubric,
    TrapVerdict,
)

_BASE_TIME = datetime(2026, 11, 28, 9, 0, tzinfo=UTC)


def _make_fix_plan(*, language: str = "vi") -> PublicInterviewPlan:
    """Tạo PublicInterviewPlan chuẩn FIX phục vụ test báo cáo."""
    return PublicInterviewPlan(
        technical_language=language,  # type: ignore[arg-type]
        jd_requirements=[
            JdRequirement(
                id="R1",
                summary="Fine-tune LLM bằng LoRA",
                evidence="Kinh nghiệm fine-tune LLM bằng LoRA.",
                topic="NLP_LLM",
                difficulty_tier="advanced",
                importance="must",
                evidenced_in_profile=True,
            ),
            JdRequirement(
                id="R2",
                summary="Triển khai mô hình bằng Docker",
                evidence="Biết đóng gói dịch vụ bằng Docker.",
                topic="Other",
                difficulty_tier="fundamental",
                importance="nice",
                evidenced_in_profile=False,
            ),
            JdRequirement(
                id="R3",
                summary="Đánh giá mô hình bằng F1-score",
                evidence="Đánh giá phân loại bằng F1-score.",
                topic="ML_Fundamentals",
                difficulty_tier="fundamental",
                importance="must",
                evidenced_in_profile=True,
            ),
        ],
        stage_plan=StagePlan(
            goals=[
                StageGoal(
                    stage="intro_project",
                    objective="Giới thiệu bản thân và dự án.",
                    seed_question="Could you introduce yourself and your main AI project?",
                ),
                StageGoal(stage="project_deep_dive", objective="Đào sâu kiến trúc dự án."),
                StageGoal(
                    stage="skills",
                    objective="Kiểm tra kỹ năng PyTorch.",
                    seed_question="Bạn kiểm soát gradient và bộ nhớ trong PyTorch ra sao?",
                ),
                StageGoal(stage="technical", objective="Kiểm tra kiến thức kỹ thuật."),
                StageGoal(stage="jd_gap", objective="Hỏi bổ sung yêu cầu JD còn thiếu."),
                StageGoal(
                    stage="scenario",
                    objective="Kiểm tra xử lý tình huống thực tế.",
                    seed_question="Khi chatbot trả lời sai cho người dùng, bạn xử lý thế nào?",
                ),
            ],
            projects=["Chatbot hỗ trợ khách hàng dùng LLM"],
            skills=["PyTorch"],
        ),
        topics=[
            TopicPublic(
                topic_id="T1",
                name="Kiến trúc chatbot hỗ trợ khách hàng",
                stage="project_deep_dive",
                difficulty_tier="fundamental",
                jd_requirement_ids=[],
                seed_question="Kiến trúc chatbot của bạn xử lý ngữ cảnh ra sao?",
            ),
            TopicPublic(
                topic_id="T2",
                name="Fine-tune bằng LoRA",
                stage="technical",
                difficulty_tier="advanced",
                jd_requirement_ids=["R1"],
                seed_question="Bạn áp dụng LoRA khi tinh chỉnh mô hình như thế nào?",
            ),
            TopicPublic(
                topic_id="T3",
                name="Kỹ năng PyTorch",
                stage="skills",
                difficulty_tier="fundamental",
                jd_requirement_ids=[],
                seed_question="Bạn debug lỗi tràn bộ nhớ khi dùng PyTorch thế nào?",
            ),
            TopicPublic(
                topic_id="T4",
                name="Xử lý mô hình trả lời sai",
                stage="scenario",
                difficulty_tier="fundamental",
                jd_requirement_ids=[],
                seed_question="Khi mô hình sinh câu trả lời sai trên production, bạn làm gì?",
            ),
            TopicPublic(
                topic_id="T5",
                name="Triển khai bằng Docker",
                stage="jd_gap",
                difficulty_tier="fundamental",
                jd_requirement_ids=["R2"],
                seed_question="Bạn tối ưu dung lượng image Docker cho dịch vụ ML ra sao?",
            ),
        ],
        glossary=["PyTorch", "LoRA", "Docker"],
    )


def _make_fix_rubric() -> SealedRubric:
    """Tạo SealedRubric chuẩn FIX với chuỗi đánh dấu dễ kiểm rò rỉ trong báo cáo."""
    return SealedRubric(
        session_id="sess_test_01",
        topic_rubrics=[
            TopicRubric(
                topic_id="T1",
                core_technical_truth="TRUTH-SEALED-T1 kết hợp truy xuất và phản hồi nhanh.",
                common_misconceptions_traps=[],
                must_have_keys=[
                    RubricKey(key_id="K1", key="T1-KEY-1 tách truy vấn.", points=5.0),
                    RubricKey(key_id="K2", key="T1-KEY-2 kiểm soát độ trễ.", points=5.0),
                ],
                provenance="generated",
                source_question_id=None,
            ),
            TopicRubric(
                topic_id="T2",
                core_technical_truth="TRUTH-SEALED-T2 LoRA huấn luyện hai ma trận hạng thấp.",
                common_misconceptions_traps=[
                    RubricTrap(
                        trap_id="M1",
                        trap="T2-TRAP-1 LoRA làm suy luận nhanh hơn.",
                        penalty=2.0,
                        critical=False,
                    ),
                    RubricTrap(
                        trap_id="M2",
                        trap="T2-TRAP-2 LoRA cập nhật toàn bộ trọng số gốc.",
                        penalty=3.0,
                        critical=True,
                    ),
                ],
                must_have_keys=[
                    RubricKey(key_id="K1", key="T2-KEY-1 dùng hai ma trận hạng thấp.", points=4.0),
                    RubricKey(
                        key_id="K2",
                        key="T2-KEY-2 đóng băng trọng số tiền huấn luyện.",
                        points=3.0,
                    ),
                    RubricKey(
                        key_id="K3",
                        key="T2-KEY-3 gộp trọng số nên tốc độ giữ nguyên.",
                        points=3.0,
                    ),
                ],
                provenance="generated",
                source_question_id=None,
            ),
            TopicRubric(
                topic_id="T3",
                core_technical_truth="TRUTH-SEALED-T3 autograd dựng đồ thị động theo lượt.",
                common_misconceptions_traps=[],
                must_have_keys=[
                    RubricKey(key_id="K1", key="T3-KEY-1 đồ thị tính toán động.", points=5.0),
                    RubricKey(key_id="K2", key="T3-KEY-2 xóa gradient đúng lúc.", points=5.0),
                ],
                provenance="reviewed",
                source_question_id="pytorch_autograd_01",
            ),
            TopicRubric(
                topic_id="T4",
                core_technical_truth="TRUTH-SEALED-T4 ghi log lỗi và theo dõi chỉ số.",
                common_misconceptions_traps=[],
                must_have_keys=[
                    RubricKey(key_id="K1", key="T4-KEY-1 phân tích lỗi.", points=5.0),
                    RubricKey(key_id="K2", key="T4-KEY-2 đo lường chỉ số.", points=5.0),
                ],
                provenance="generated",
                source_question_id=None,
            ),
            TopicRubric(
                topic_id="T5",
                core_technical_truth="TRUTH-SEALED-T5 tối ưu tầng image Docker cho dịch vụ.",
                common_misconceptions_traps=[],
                must_have_keys=[
                    RubricKey(key_id="K1", key="T5-KEY-1 multi-stage build.", points=5.0),
                    RubricKey(key_id="K2", key="T5-KEY-2 cache phụ thuộc.", points=5.0),
                ],
                provenance="generated",
                source_question_id=None,
            ),
        ],
        product_thinking=ProductThinkingRubric(
            criteria=[
                "Cân nhắc người dùng cuối",
                "Đo lường thành công bằng metric cụ thể",
            ]
        ),
    )


def _make_fix_transcript(*, language: str = "vi") -> Transcript:
    """Tạo Transcript chuẩn FIX với t1..t7."""

    def _ts(minute: int) -> datetime:
        return _BASE_TIME + timedelta(minutes=minute)

    return Transcript(
        session_id="sess_test_01",
        technical_language=language,  # type: ignore[arg-type]
        turns=[
            InterviewTurn(
                turn_id="t1",
                stage="intro_project",
                topic_id=None,
                kind="main",
                main_question_index=1,
                question="Please introduce yourself and your AI project.",
                answer_raw="Hello, I built a customer support chatbot using retrieval models.",
                asked_at=_ts(0),
                answered_at=_ts(1),
            ),
            InterviewTurn(
                turn_id="t2",
                stage="project_deep_dive",
                topic_id="T1",
                kind="main",
                main_question_index=2,
                question="Mô tả thiết kế tổng thể của hệ thống hội thoại?",
                answer_raw=(
                    "Hệ thống tiếp nhận câu hỏi, tìm tài liệu liên quan rồi trả lời nhanh."
                ),
                asked_at=_ts(2),
                answered_at=_ts(3),
            ),
            InterviewTurn(
                turn_id="t3",
                stage="technical",
                topic_id="T2",
                kind="main",
                main_question_index=3,
                question="Hãy trình bày cơ chế tinh chỉnh tham số hiệu quả trong mạng nơ-ron.",
                answer_raw=(
                    "Em dùng LoRA rank 8 để fine-tune, chỉ huấn luyện hai ma trận hạng thấp, "
                    "và LoRA làm mô hình suy luận nhanh hơn."
                ),
                asked_at=_ts(4),
                answered_at=_ts(5),
            ),
            InterviewTurn(
                turn_id="t4",
                stage="technical",
                topic_id="T2",
                kind="probe",
                main_question_index=3,
                probe_type="counter_example",
                question="Nếu gộp ma trận cập nhật vào trọng số gốc thì phép nhân có giảm không?",
                answer_raw=(
                    "À em nhầm, LoRA không làm suy luận nhanh hơn, "
                    "tốc độ suy luận gần như giữ nguyên sau khi gộp trọng số."
                ),
                asked_at=_ts(6),
                answered_at=_ts(7),
            ),
            InterviewTurn(
                turn_id="t5",
                stage="skills",
                topic_id="T3",
                kind="main",
                main_question_index=4,
                question="Bạn quản lý vòng lặp huấn luyện và lan truyền ngược ra sao?",
                answer_raw=(
                    "Em sử dụng PyTorch với đồ thị tính toán động và gọi zero_grad đúng lúc."
                ),
                asked_at=_ts(8),
                answered_at=_ts(9),
            ),
            InterviewTurn(
                turn_id="t6",
                stage="scenario",
                topic_id="T4",
                kind="main",
                main_question_index=5,
                question="Giả sử phản hồi tự động gây phàn nàn ngoài thực tế, bạn xử lý sao?",
                answer_raw=(
                    "Em kiểm tra lại dữ liệu đầu vào và đo tỉ lệ khách hàng hài lòng 92% "
                    "sau khi chỉnh sửa luồng sinh câu trả lời."
                ),
                asked_at=_ts(10),
                answered_at=_ts(11),
            ),
            InterviewTurn(
                turn_id="t7",
                stage="technical",
                topic_id="T2",
                kind="main",
                main_question_index=6,
                question="Khác biệt giữa cập nhật hạng thấp và tinh chỉnh toàn phần là gì?",
                answer_raw=None,
                asked_at=_ts(12),
                answered_at=None,
            ),
        ],
    )


def _sample_judgements_and_scores(
    plan: PublicInterviewPlan, rubric: SealedRubric
) -> tuple[list[TopicJudgement], list, float | None, list[GroupScore], list[JdMatchEntry]]:
    """Tạo judgements, topic_scores, overall, group_scores, jd_match cho T1..T4 (T5 not_asked)."""
    judgements = [
        TopicJudgement(
            topic_id="T1",
            key_verdicts=[
                KeyVerdict(key_id="K1", turn_id="t2", evidence_quote="tìm tài liệu", matched=True),
                KeyVerdict(key_id="K2", turn_id=None, evidence_quote=None, matched=False),
            ],
            trap_verdicts=[],
        ),
        TopicJudgement(
            topic_id="T2",
            key_verdicts=[
                KeyVerdict(
                    key_id="K1", turn_id="t3", evidence_quote="dùng LoRA rank 8", matched=True
                ),
                KeyVerdict(key_id="K2", turn_id=None, evidence_quote=None, matched=False),
                KeyVerdict(key_id="K3", turn_id=None, evidence_quote=None, matched=False),
            ],
            trap_verdicts=[
                TrapVerdict(
                    trap_id="M1",
                    turn_id="t3",
                    evidence_quote="LoRA làm mô hình suy luận nhanh hơn",
                    triggered=True,
                    followup_turn_id="t4",
                    followup_quote="LoRA không làm suy luận nhanh hơn",
                    self_corrected=True,
                ),
                TrapVerdict(trap_id="M2", turn_id=None, evidence_quote=None, triggered=False),
            ],
        ),
        TopicJudgement(
            topic_id="T3",
            key_verdicts=[
                KeyVerdict(key_id="K1", turn_id="t5", evidence_quote="đồ thị động", matched=True),
                KeyVerdict(key_id="K2", turn_id="t5", evidence_quote="gọi zero_grad", matched=True),
            ],
            trap_verdicts=[],
        ),
        TopicJudgement(
            topic_id="T4",
            key_verdicts=[
                KeyVerdict(key_id="K1", turn_id=None, evidence_quote=None, matched=False),
                KeyVerdict(
                    key_id="K2",
                    turn_id="t6",
                    evidence_quote="đo tỉ lệ khách hàng hài lòng 92%",
                    matched=True,
                ),
            ],
            trap_verdicts=[],
        ),
    ]
    topic_scores = [topic_score(rubric.rubric_for(j.topic_id), j) for j in judgements]
    topic_stages = {t.topic_id: t.stage for t in plan.topics}
    overall, group_scores = aggregate_scores(topic_scores, topic_stages)
    jd_match = jd_match_map(plan, topic_scores, strong_min_score=7.0)
    return judgements, topic_scores, overall, group_scores, jd_match


def _valid_feedback_draft() -> FeedbackDraft:
    return FeedbackDraft(
        strengths=["Giải thích mạch lạc về cách cập nhật hạng thấp."],
        weaknesses=["Cần củng cố hiểu biết về ảnh hưởng tốc độ suy luận."],
        improvement_plan=["Ôn lại công thức gộp trọng số LoRA và đo độ trễ."],
    )


def _valid_pt_draft() -> ProductThinkingDraft:
    return ProductThinkingDraft(
        assessments=[
            ProductThinkingAssessmentDraft(
                criterion_index=1,
                turn_id="t2",
                evidence_quote="tìm tài liệu liên quan",
                observed=True,
            ),
            ProductThinkingAssessmentDraft(
                criterion_index=2,
                turn_id="t6",
                evidence_quote="đo tỉ lệ khách hàng hài lòng 92%",
                observed=True,
            ),
        ],
        summary="Ứng viên chú ý đến trải nghiệm phản hồi nhanh và có chỉ số đo lường.",
    )


def _star_t6_valid() -> StarRewriteDraft:
    return StarRewriteDraft(
        turn_id="t6",
        situation="Phản hồi tự động của chatbot gây phàn nàn từ người dùng.",
        task="Cần khoanh vùng nguyên nhân lỗi và cải thiện mức độ hài lòng.",
        action="Kiểm tra lại dữ liệu đầu vào và chỉnh sửa luồng sinh câu trả lời.",
        result="Đạt tỉ lệ khách hàng hài lòng 92% sau khi điều chỉnh.",
    )


def _star_t6_fabricated_number() -> StarRewriteDraft:
    return StarRewriteDraft(
        turn_id="t6",
        situation="Phản hồi tự động gây phàn nàn ngoài thực tế.",
        task="Cần nâng cao mức độ hài lòng của người dùng.",
        action="Kiểm tra dữ liệu đầu vào và sửa luồng sinh câu trả lời.",
        result="Đạt tỉ lệ hài lòng 95% sau 2 tuần vận hành.",
    )


def test_extract_numbers_normalizes_comma() -> None:
    """extract_numbers trích số nguyên/thập phân và chuẩn hóa dấu phẩy thành chấm."""
    assert extract_numbers("đạt 92% sau 3,5 giờ") == {"92", "3.5"}


def test_extract_proper_nouns_filters_sentence_starts_and_pronoun() -> None:
    """extract_proper_nouns giữ tên riêng thực thụ và bỏ chữ đầu câu hay đại từ 'I'."""
    assert extract_proper_nouns("Em dùng PyTorch và LoRA.") == {"pytorch", "lora"}
    assert extract_proper_nouns("I trained it with XGBoost") == {"xgboost"}
    assert extract_proper_nouns("Dự án dùng RAG. Kết quả tốt") == {"rag"}


def test_integrity_violations_numbers_proper_nouns_placeholder_and_token_match() -> None:
    """Kiểm liêm chính STAR trên nguồn t6: số, tên riêng, placeholder và so khớp theo token."""
    transcript = _make_fix_transcript()
    source_texts = [transcript.turns[5].answer_raw or ""]

    assert integrity_violations(_star_t6_valid(), source_texts) == []
    assert integrity_violations(_star_t6_fabricated_number(), source_texts) != []

    with_tf = _star_t6_valid().model_copy(
        update={"action": "Huấn luyện lại mô hình bằng TensorFlow trên dữ liệu mới."}
    )
    assert integrity_violations(with_tf, source_texts) != []

    with_placeholder = _star_t6_valid().model_copy(
        update={"result": "Giảm tỉ lệ phàn nàn xuống [bổ sung số liệu của bạn]."}
    )
    assert integrity_violations(with_placeholder, source_texts) == []

    # Nguồn chứa 'storage' nhưng không có token 'RAG' -> bản viết có 'RAG' vẫn vi phạm.
    with_rag = _star_t6_valid().model_copy(update={"action": "Bổ sung tầng RAG để kiểm chứng."})
    assert integrity_violations(with_rag, ["Hệ thống dùng object storage để lưu dữ liệu."]) != []


def test_build_report_star_regen_keeps_valid_regenerated() -> None:
    """Bản STAR có số lạ kích hoạt 1 lời gọi StarRegenOutput và giữ bản hợp lệ sau sinh lại."""
    plan = _make_fix_plan()
    rubric = _make_fix_rubric()
    transcript = _make_fix_transcript()
    judgements, topic_scores, overall, group_scores, jd_match = _sample_judgements_and_scores(
        plan, rubric
    )
    llm = FakeLLM(
        structured_responses={
            FeedbackDraft: [_valid_feedback_draft()],
            ProductThinkingDraft: [_valid_pt_draft()],
            StyleDraft: [
                StyleDraft(
                    feedback=["Nên trình bày ngắn gọn theo tình huống và kết quả."],
                    star_rewrites=[_star_t6_fabricated_number()],
                )
            ],
            StarRegenOutput: [StarRegenOutput(star_rewrites=[_star_t6_valid()])],
        }
    )

    report, counts = asyncio.run(
        build_report(
            plan=plan,
            rubric=rubric,
            transcript=transcript,
            judgements=judgements,
            topic_scores=topic_scores,
            overall_score=overall,
            group_scores=group_scores,
            jd_match=jd_match,
            llm=llm,
            settings=Settings(_env_file=None, report_star_regen_attempts=1),
            tally=UsageTally(),
            bank_version="bank_v1",
        )
    )
    assert len([c for c in llm.calls if c.output_type is StarRegenOutput]) == 1
    assert len(report.style.star_rewrites) == 1
    assert report.style.star_rewrites[0].turn_id == "t6"
    assert counts["star_regenerated"] == 1
    assert counts["star_dropped"] == 0


def test_build_report_star_regen_drops_still_invalid_and_keeps_other() -> None:
    """Sinh lại vẫn vi phạm thì bỏ bản lỗi và giữ bản hợp lệ khác."""
    plan = _make_fix_plan()
    rubric = _make_fix_rubric()
    transcript = _make_fix_transcript()
    judgements, topic_scores, overall, group_scores, jd_match = _sample_judgements_and_scores(
        plan, rubric
    )
    valid_t2 = StarRewriteDraft(
        turn_id="t2",
        situation="Hệ thống tiếp nhận yêu cầu từ khách hàng.",
        task="Cần tìm tài liệu liên quan để phản hồi.",
        action="Tìm tài liệu phù hợp rồi tạo câu trả lời ngắn.",
        result="Phản hồi ngắn gọn giúp giảm thời gian chờ.",
    )
    llm = FakeLLM(
        structured_responses={
            FeedbackDraft: [_valid_feedback_draft()],
            ProductThinkingDraft: [_valid_pt_draft()],
            StyleDraft: [
                StyleDraft(
                    feedback=[],
                    star_rewrites=[valid_t2, _star_t6_fabricated_number()],
                )
            ],
            StarRegenOutput: [StarRegenOutput(star_rewrites=[_star_t6_fabricated_number()])],
        }
    )

    report, counts = asyncio.run(
        build_report(
            plan=plan,
            rubric=rubric,
            transcript=transcript,
            judgements=judgements,
            topic_scores=topic_scores,
            overall_score=overall,
            group_scores=group_scores,
            jd_match=jd_match,
            llm=llm,
            settings=Settings(_env_file=None, report_star_regen_attempts=1),
            tally=UsageTally(),
            bank_version="bank_v1",
        )
    )
    assert [r.turn_id for r in report.style.star_rewrites] == ["t2"]
    assert counts["star_kept"] == 1
    assert counts["star_dropped"] == 1


def test_build_report_star_drops_unknown_turn_without_regen() -> None:
    """turn_id không tồn tại hoặc chưa trả lời bị bỏ ngay, không gọi StarRegenOutput."""
    plan = _make_fix_plan()
    rubric = _make_fix_rubric()
    transcript = _make_fix_transcript()
    judgements, topic_scores, overall, group_scores, jd_match = _sample_judgements_and_scores(
        plan, rubric
    )
    llm = FakeLLM(
        structured_responses={
            FeedbackDraft: [_valid_feedback_draft()],
            ProductThinkingDraft: [_valid_pt_draft()],
            StyleDraft: [
                StyleDraft(
                    feedback=[],
                    star_rewrites=[
                        _star_t6_valid().model_copy(update={"turn_id": "t99"}),
                        _star_t6_valid().model_copy(update={"turn_id": "t7"}),
                    ],
                )
            ],
        }
    )

    report, counts = asyncio.run(
        build_report(
            plan=plan,
            rubric=rubric,
            transcript=transcript,
            judgements=judgements,
            topic_scores=topic_scores,
            overall_score=overall,
            group_scores=group_scores,
            jd_match=jd_match,
            llm=llm,
            settings=Settings(_env_file=None, report_star_regen_attempts=1),
            tally=UsageTally(),
            bank_version="bank_v1",
        )
    )
    assert report.style.star_rewrites == []
    assert counts["star_dropped"] == 2
    assert not any(c.output_type is StarRegenOutput for c in llm.calls)


def test_build_report_star_drops_immediately_when_regen_attempts_zero() -> None:
    """report_star_regen_attempts=0 bỏ ngay bản vi phạm và không gọi sinh lại."""
    plan = _make_fix_plan()
    rubric = _make_fix_rubric()
    transcript = _make_fix_transcript()
    judgements, topic_scores, overall, group_scores, jd_match = _sample_judgements_and_scores(
        plan, rubric
    )
    llm = FakeLLM(
        structured_responses={
            FeedbackDraft: [_valid_feedback_draft()],
            ProductThinkingDraft: [_valid_pt_draft()],
            StyleDraft: [
                StyleDraft(feedback=[], star_rewrites=[_star_t6_fabricated_number()]),
            ],
        }
    )

    report, counts = asyncio.run(
        build_report(
            plan=plan,
            rubric=rubric,
            transcript=transcript,
            judgements=judgements,
            topic_scores=topic_scores,
            overall_score=overall,
            group_scores=group_scores,
            jd_match=jd_match,
            llm=llm,
            settings=Settings(_env_file=None, report_star_regen_attempts=0),
            tally=UsageTally(),
            bank_version="bank_v1",
        )
    )
    assert report.style.star_rewrites == []
    assert counts["star_dropped"] == 1
    assert not any(c.output_type is StarRegenOutput for c in llm.calls)


def test_verify_product_thinking_quotes_stages_and_invalid_index() -> None:
    """verify_product_thinking kiểm quote, lọc stage cho phép, bỏ index lạ và đếm chính xác."""
    transcript = _make_fix_transcript()
    criteria = ["Cân nhắc người dùng cuối", "Đo lường thành công bằng metric cụ thể"]
    draft = ProductThinkingDraft(
        assessments=[
            ProductThinkingAssessmentDraft(
                criterion_index=1,
                turn_id="t6",
                evidence_quote="đo tỉ lệ khách hàng hài lòng 92%",
                observed=True,
            ),
            ProductThinkingAssessmentDraft(
                criterion_index=2,
                turn_id="t6",
                evidence_quote="trích dẫn bịa đặt hoàn toàn",
                observed=True,
            ),
            ProductThinkingAssessmentDraft(
                criterion_index=9,
                turn_id="t6",
                evidence_quote="đo tỉ lệ khách hàng hài lòng 92%",
                observed=True,
            ),
        ],
        summary="Tóm tắt đánh giá tư duy sản phẩm của ứng viên.",
    )
    report, unverified = verify_product_thinking(
        draft, criteria, transcript, settings=Settings(_env_file=None)
    )
    assert report.criteria[0].observed is True
    assert report.criteria[1].observed is False
    assert report.criteria[1].turn_id is None
    assert report.criteria[1].evidence_quote is None
    assert len(report.criteria) == 2
    assert report.observed_count == 1
    assert unverified == 1

    # Trích dẫn nằm ở lượt technical (t3) không thuộc 3 stage PT -> hạ thành chưa thể hiện.
    wrong_stage_draft = ProductThinkingDraft(
        assessments=[
            ProductThinkingAssessmentDraft(
                criterion_index=1,
                turn_id="t3",
                evidence_quote="dùng LoRA rank 8 để fine-tune",
                observed=True,
            ),
        ],
        summary="Tóm tắt đánh giá tư duy sản phẩm khi quote sai stage.",
    )
    wrong_stage_report, wrong_stage_unverified = verify_product_thinking(
        wrong_stage_draft, criteria, transcript, settings=Settings(_env_file=None)
    )
    assert wrong_stage_report.criteria[0].observed is False
    assert wrong_stage_report.observed_count == 0
    assert wrong_stage_unverified == 1


def test_product_thinking_does_not_affect_scores() -> None:
    """Product Thinking tất cả observed hay không observed đều cho cùng điểm kỹ thuật."""
    plan = _make_fix_plan()
    rubric = _make_fix_rubric()
    transcript = _make_fix_transcript()
    judgements, topic_scores, overall, group_scores, jd_match = _sample_judgements_and_scores(
        plan, rubric
    )

    def _run_with_pt(pt_draft: ProductThinkingDraft) -> EvaluationReport:
        llm = FakeLLM(
            structured_responses={
                FeedbackDraft: [_valid_feedback_draft()],
                ProductThinkingDraft: [pt_draft],
                StyleDraft: [StyleDraft(feedback=[], star_rewrites=[])],
            }
        )
        rep, _ = asyncio.run(
            build_report(
                plan=plan,
                rubric=rubric,
                transcript=transcript,
                judgements=judgements,
                topic_scores=topic_scores,
                overall_score=overall,
                group_scores=group_scores,
                jd_match=jd_match,
                llm=llm,
                settings=Settings(_env_file=None),
                tally=UsageTally(),
                bank_version="v1",
            )
        )
        return rep

    rep_all = _run_with_pt(_valid_pt_draft())
    rep_none = _run_with_pt(
        ProductThinkingDraft(
            assessments=[],
            summary="Chưa ghi nhận biểu hiện tư duy sản phẩm rõ rệt.",
        )
    )
    assert rep_all.product_thinking.observed_count == 2
    assert rep_none.product_thinking.observed_count == 0
    assert rep_all.overall_score == rep_none.overall_score
    assert rep_all.group_scores == rep_none.group_scores


def test_build_report_topic_provenance_visibility_disclaimer_and_versions() -> None:
    """Báo cáo giữ provenance, giấu truth và key thiếu, dùng đúng disclaimer và versions."""
    plan = _make_fix_plan()
    rubric = _make_fix_rubric()
    transcript = _make_fix_transcript()
    judgements, topic_scores, overall, group_scores, jd_match = _sample_judgements_and_scores(
        plan, rubric
    )
    llm = FakeLLM(
        structured_responses={
            FeedbackDraft: [_valid_feedback_draft()],
            ProductThinkingDraft: [_valid_pt_draft()],
            StyleDraft: [StyleDraft(feedback=[], star_rewrites=[_star_t6_valid()])],
        }
    )
    report, _ = asyncio.run(
        build_report(
            plan=plan,
            rubric=rubric,
            transcript=transcript,
            judgements=judgements,
            topic_scores=topic_scores,
            overall_score=overall,
            group_scores=group_scores,
            jd_match=jd_match,
            llm=llm,
            settings=Settings(_env_file=None),
            tally=UsageTally(),
            bank_version=None,
        )
    )

    by_topic = {t.topic_id: t for t in report.topics}
    assert by_topic["T3"].provenance == "reviewed"
    assert by_topic["T2"].provenance == "generated"
    assert by_topic["T5"].status == "not_asked"
    assert by_topic["T5"].score is None
    assert by_topic["T2"].matched_keys == ["T2-KEY-1 dùng hai ma trận hạng thấp."]
    assert by_topic["T2"].missed_key_count == 2
    assert [t.text for t in by_topic["T2"].triggered_traps] == [
        "T2-TRAP-1 LoRA làm suy luận nhanh hơn."
    ]
    assert report.disclaimer == DISCLAIMER_VI
    assert set(report.versions.prompts) == set(EVALUATION_PROMPT_KEYS)
    assert report.versions.bank_version == "unknown"

    dumped = report.model_dump_json()
    for hidden in (
        "TRUTH-SEALED-T1",
        "TRUTH-SEALED-T2",
        "TRUTH-SEALED-T3",
        "T2-KEY-2",
        "T2-KEY-3",
        "T2-TRAP-2",
        "T5-KEY-1",
    ):
        assert hidden not in dumped

    # Kiểm bản tiếng Anh trả về DISCLAIMER_EN.
    plan_en = _make_fix_plan(language="en")
    transcript_en = _make_fix_transcript(language="en")
    llm_en = FakeLLM(
        structured_responses={
            FeedbackDraft: [_valid_feedback_draft()],
            ProductThinkingDraft: [_valid_pt_draft()],
            StyleDraft: [StyleDraft(feedback=[], star_rewrites=[])],
        }
    )
    report_en, _ = asyncio.run(
        build_report(
            plan=plan_en,
            rubric=rubric,
            transcript=transcript_en,
            judgements=judgements,
            topic_scores=topic_scores,
            overall_score=overall,
            group_scores=group_scores,
            jd_match=jd_match,
            llm=llm_en,
            settings=Settings(_env_file=None),
            tally=UsageTally(),
            bank_version="hash123",
        )
    )
    assert report_en.disclaimer == DISCLAIMER_EN
    assert report_en.versions.bank_version == "hash123"


def test_report_schema_validators_reject_invalid_payloads() -> None:
    """Validator của EvaluationReport, TopicReport và ProductThinkingReport chặn dữ liệu sai."""
    forbidden_fields = {
        "core_technical_truth",
        "must_have_keys",
        "common_misconceptions_traps",
        "red_flags",
    }
    assert set(EvaluationReport.model_fields).isdisjoint(forbidden_fields)
    assert EvaluationReport.model_config.get("extra") == "forbid"

    with pytest.raises(ValidationError):
        TopicReport(
            topic_id="T5",
            name="Triển khai bằng Docker",
            stage="jd_gap",
            group="jd_gap",
            status="not_asked",
            provenance="generated",
            score=5.0,
            capped_by_critical=False,
            matched_keys=[],
            missed_key_count=0,
            triggered_traps=[],
            suspected_stt_errors=[],
        )

    with pytest.raises(ValidationError):
        ProductThinkingReport(
            criteria=[
                ProductThinkingCriterionResult(
                    criterion="Cân nhắc người dùng cuối",
                    observed=True,
                    turn_id="t6",
                    evidence_quote="khách hàng hài lòng 92%",
                )
            ],
            observed_count=0,
            summary="Tóm tắt đánh giá tư duy sản phẩm hợp lệ.",
        )

    valid_groups = [
        GroupScore(
            group="project", nominal_weight=0.3, effective_weight=0.35, score=8.0, topic_ids=["T1"]
        ),
        GroupScore(
            group="skills_technical",
            nominal_weight=0.4,
            effective_weight=0.47,
            score=6.0,
            topic_ids=["T2"],
        ),
        GroupScore(
            group="jd_gap", nominal_weight=0.15, effective_weight=0.0, score=None, topic_ids=[]
        ),
        GroupScore(
            group="scenario",
            nominal_weight=0.15,
            effective_weight=0.18,
            score=7.0,
            topic_ids=["T4"],
        ),
    ]
    base_payload: dict[str, object] = {
        "schema_version": 1,
        "session_id": "sess_test_01",
        "language": "vi",
        "overall_score": 7.0,
        "group_scores": valid_groups,
        "topics": [],
        "jd_match": [],
        "strengths": ["Điểm mạnh rõ ràng."],
        "weaknesses": [],
        "improvement_plan": ["Ôn lại phần suy luận."],
        "product_thinking": ProductThinkingReport(
            criteria=[], observed_count=0, summary="Tóm tắt tư duy sản phẩm đủ dài."
        ),
        "style": StyleReport(feedback=[], star_rewrites=[]),
        "disclaimer": DISCLAIMER_VI,
        "versions": ReportVersions(prompts={"judge": "judge-v1"}, models={}, bank_version="v1"),
    }

    with pytest.raises(ValidationError):
        EvaluationReport.model_validate({**base_payload, "group_scores": valid_groups[:3]})

    dup_groups = [*valid_groups[:3], valid_groups[0]]
    with pytest.raises(ValidationError):
        EvaluationReport.model_validate({**base_payload, "group_scores": dup_groups})


def test_integrity_violations_catches_fabricated_bracketed_text_keeps_standard_placeholders() -> (
    None
):
    """Đoạn ngoặc vuông bịa vẫn bị bắt vi phạm; chuỗi giữ chỗ chuẩn được bỏ qua."""
    transcript = _make_fix_transcript()
    source_texts = [transcript.turns[5].answer_raw or ""]

    fabricated = _star_t6_valid().model_copy(
        update={"result": "Mức hài lòng tăng [lên 99% sau 2 tuần tại Viettel]."}
    )
    violations = integrity_violations(fabricated, source_texts)
    assert violations != []
    joined = " ".join(violations).casefold()
    assert "99" in joined
    assert "2" in joined
    assert "viettel" in joined

    vi_placeholder = _star_t6_valid().model_copy(
        update={"result": "Giảm tỉ lệ phàn nàn xuống [bổ sung số liệu của bạn]."}
    )
    assert integrity_violations(vi_placeholder, source_texts) == []

    en_placeholder = _star_t6_valid().model_copy(
        update={"result": "Improved user satisfaction to [add your own figure]."}
    )
    assert integrity_violations(en_placeholder, source_texts) == []


def test_build_report_prevents_unmatched_key_leak_in_suspected_stt_errors() -> None:
    """EvaluationReport không chứa văn bản key chưa đạt do judge viết trong suspected_stt_errors."""
    plan = _make_fix_plan()
    rubric = _make_fix_rubric()
    transcript = _make_fix_transcript()
    judgements, topic_scores, overall, group_scores, jd_match = _sample_judgements_and_scores(
        plan, rubric
    )

    def _run_with_stt(stt_entries: list[str]) -> EvaluationReport:
        modified_judgements = [
            j.model_copy(update={"suspected_stt_errors": stt_entries}) if j.topic_id == "T2" else j
            for j in judgements
        ]
        llm = FakeLLM(
            structured_responses={
                FeedbackDraft: [_valid_feedback_draft()],
                ProductThinkingDraft: [_valid_pt_draft()],
                StyleDraft: [StyleDraft(feedback=[], star_rewrites=[_star_t6_valid()])],
            }
        )
        rep, _ = asyncio.run(
            build_report(
                plan=plan,
                rubric=rubric,
                transcript=transcript,
                judgements=modified_judgements,
                topic_scores=topic_scores,
                overall_score=overall,
                group_scores=group_scores,
                jd_match=jd_match,
                llm=llm,
                settings=Settings(_env_file=None),
                tally=UsageTally(),
                bank_version="v1",
            )
        )
        return rep

    # Ca 1: trộn văn bản key chưa đạt, gợi ý sửa của judge và trích hợp lệ từ t3.
    mixed_report = _run_with_stt(
        [
            "T2-KEY-3 gộp trọng số nên tốc độ giữ nguyên",
            "t3: dùng LoRA rank 8 -> gợi ý sửa: T2-KEY-2 đóng băng trọng số",
            "t3: chỉ huấn luyện hai ma trận hạng thấp",
            "dùng LoRA rank 8 để fine-tune",
        ]
    )
    dumped = mixed_report.model_dump_json()
    for forbidden in (
        "T2-KEY-2",
        "T2-KEY-3",
        "đóng băng trọng số",
        "gộp trọng số nên tốc độ giữ nguyên",
        "gợi ý sửa",
        "TRUTH-SEALED-T2",
    ):
        assert forbidden not in dumped

    t2_report = next(t for t in mixed_report.topics if t.topic_id == "T2")
    assert len(t2_report.suspected_stt_errors) >= 1
    for entry in t2_report.suspected_stt_errors:
        entry_text = entry if isinstance(entry, str) else entry.model_dump_json()
        # Mục giữ lại phải là chữ của chính ứng viên (trích nguyên văn từ một câu trả lời).
        answers = [t.answer_raw or "" for t in transcript.turns]
        assert any(entry_text in answer for answer in answers)
        assert "T2-KEY-2" not in entry_text
        assert "T2-KEY-3" not in entry_text
        assert "gợi ý sửa" not in entry_text

    # Ca 2: toàn bộ mục đều chứa key chưa đạt hoặc trích bịa -> bị loại sạch.
    all_bad_report = _run_with_stt(
        [
            "T2-KEY-2 đóng băng trọng số tiền huấn luyện",
            "t3: đoạn trích bịa hoàn toàn không có trong câu trả lời",
        ]
    )
    assert "T2-KEY-2" not in all_bad_report.model_dump_json()
    t2_all_bad = next(t for t in all_bad_report.topics if t.topic_id == "T2")
    assert t2_all_bad.suspected_stt_errors == []


def test_build_report_rejects_fuzzy_padded_key_leak_in_suspected_stt_errors() -> None:
    """Mục suspected_stt_errors nối thêm key vào 85 ký tự đầu t3 hoặc sửa cụm giữa bị loại bỏ."""
    plan = _make_fix_plan()
    rubric = _make_fix_rubric()
    transcript = _make_fix_transcript()
    judgements, topic_scores, overall, group_scores, jd_match = _sample_judgements_and_scores(
        plan, rubric
    )
    t3_answer = transcript.turns[2].answer_raw
    assert t3_answer is not None
    padded_leak = t3_answer[:85] + " đóng băng trọng số"
    mid_leak = t3_answer.replace("chỉ huấn luyện", "đóng băng gốc")

    modified_judgements = [
        j.model_copy(update={"suspected_stt_errors": [padded_leak, mid_leak]})
        if j.topic_id == "T2"
        else j
        for j in judgements
    ]
    llm = FakeLLM(
        structured_responses={
            FeedbackDraft: [_valid_feedback_draft()],
            ProductThinkingDraft: [_valid_pt_draft()],
            StyleDraft: [StyleDraft(feedback=[], star_rewrites=[_star_t6_valid()])],
        }
    )
    report, _ = asyncio.run(
        build_report(
            plan=plan,
            rubric=rubric,
            transcript=transcript,
            judgements=modified_judgements,
            topic_scores=topic_scores,
            overall_score=overall,
            group_scores=group_scores,
            jd_match=jd_match,
            llm=llm,
            settings=Settings(_env_file=None),
            tally=UsageTally(),
            bank_version="v1",
        )
    )
    t2_report = next(t for t in report.topics if t.topic_id == "T2")
    assert t2_report.suspected_stt_errors == []
    dumped = report.model_dump_json()
    assert "đóng băng trọng số" not in dumped
    assert "đóng băng gốc" not in dumped


def test_build_report_keeps_verbatim_stt_snippet_using_answer_text() -> None:
    """Chuỗi con nguyên văn khác hoa/thường và khoảng trắng được giữ theo đúng chữ câu trả lời."""
    plan = _make_fix_plan()
    rubric = _make_fix_rubric()
    transcript = _make_fix_transcript()
    judgements, topic_scores, overall, group_scores, jd_match = _sample_judgements_and_scores(
        plan, rubric
    )
    modified_judgements = [
        j.model_copy(
            update={
                "suspected_stt_errors": [
                    "  em   DÙNG   lora   RANK 8   để   FINE-TUNE  ",
                    "  sử   dụng   PYTORCH   với   đồ   thị  ",
                ]
            }
        )
        if j.topic_id == "T2"
        else j
        for j in judgements
    ]
    llm = FakeLLM(
        structured_responses={
            FeedbackDraft: [_valid_feedback_draft()],
            ProductThinkingDraft: [_valid_pt_draft()],
            StyleDraft: [StyleDraft(feedback=[], star_rewrites=[_star_t6_valid()])],
        }
    )
    report, _ = asyncio.run(
        build_report(
            plan=plan,
            rubric=rubric,
            transcript=transcript,
            judgements=modified_judgements,
            topic_scores=topic_scores,
            overall_score=overall,
            group_scores=group_scores,
            jd_match=jd_match,
            llm=llm,
            settings=Settings(_env_file=None),
            tally=UsageTally(),
            bank_version="v1",
        )
    )
    t2_report = next(t for t in report.topics if t.topic_id == "T2")
    assert t2_report.suspected_stt_errors == [
        "Em dùng LoRA rank 8 để fine-tune",
        "sử dụng PyTorch với đồ thị",
    ]
