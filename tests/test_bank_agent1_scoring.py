"""Unit tests cho tính điểm thuần (`scoring.py`) và schema điểm của báo cáo."""

import ast
from datetime import UTC, datetime
from itertools import combinations
from pathlib import Path

import pytest
from pydantic import ValidationError

from src.agent1_evaluator.scoring import (
    CRITICAL_DEFENDED_CAP,
    GROUP_WEIGHTS,
    SELF_CORRECTED_PENALTY,
    STAGE_GROUPS,
    aggregate_scores,
    group_for_stage,
    jd_match_map,
    topic_score,
)
from src.core.config import PROJECT_ROOT
from src.schemas.public import (
    JdRequirement,
    PublicInterviewPlan,
    Stage,
    StageGoal,
    StagePlan,
    TopicPublic,
)
from src.schemas.report import (
    EvaluationReport,
    GroupScore,
    JdMatchEntry,
    ProductThinkingReport,
    ReportVersions,
    StyleReport,
)
from src.schemas.sealed import (
    KeyVerdict,
    ProductThinkingRubric,
    RubricKey,
    RubricTrap,
    SealedRubric,
    TopicJudgement,
    TopicRubric,
    TopicScoreResult,
    TrapVerdict,
)

_BASE_TIME = datetime(2026, 11, 28, 9, 0, tzinfo=UTC)
_ = _BASE_TIME


def _make_fix_plan(*, include_r1_on_t1: bool = False) -> PublicInterviewPlan:
    """Tạo PublicInterviewPlan chuẩn FIX với T1..T5 và R1..R3."""
    return PublicInterviewPlan(
        technical_language="vi",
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
                jd_requirement_ids=["R1"] if include_r1_on_t1 else [],
                seed_question="Kiến trúc chatbot của bạn xử lý ngữ cảnh ra sao?",
                probe_hints=["Đào sâu luồng truy xuất ngữ cảnh."],
            ),
            TopicPublic(
                topic_id="T2",
                name="Fine-tune bằng LoRA",
                stage="technical",
                difficulty_tier="advanced",
                jd_requirement_ids=["R1"],
                seed_question="Bạn áp dụng LoRA khi tinh chỉnh mô hình như thế nào?",
                probe_hints=["Hỏi về ảnh hưởng của LoRA lên tốc độ suy luận."],
            ),
            TopicPublic(
                topic_id="T3",
                name="Kỹ năng PyTorch",
                stage="skills",
                difficulty_tier="fundamental",
                jd_requirement_ids=[],
                seed_question="Bạn debug lỗi tràn bộ nhớ khi dùng PyTorch thế nào?",
                probe_hints=["Hỏi về cơ chế autograd."],
            ),
            TopicPublic(
                topic_id="T4",
                name="Xử lý mô hình trả lời sai",
                stage="scenario",
                difficulty_tier="fundamental",
                jd_requirement_ids=[],
                seed_question="Khi mô hình sinh câu trả lời sai trên production, bạn làm gì?",
                probe_hints=["Hỏi cách đo lường phản hồi người dùng."],
            ),
            TopicPublic(
                topic_id="T5",
                name="Triển khai bằng Docker",
                stage="jd_gap",
                difficulty_tier="fundamental",
                jd_requirement_ids=["R2"],
                seed_question="Bạn tối ưu dung lượng image Docker cho dịch vụ ML ra sao?",
                probe_hints=["Hỏi về multi-stage build."],
            ),
        ],
        glossary=["PyTorch", "LoRA", "Docker"],
    )


def _make_fix_t2_rubric() -> TopicRubric:
    """Tạo TopicRubric cho chủ đề T2 của FIX: K1=4, K2=3, K3=3; M1=2, M2=3 (critical)."""
    return TopicRubric(
        topic_id="T2",
        core_technical_truth=(
            "LoRA đóng băng trọng số gốc và huấn luyện hai ma trận hạng thấp song song, "
            "sau khi gộp trọng số thì không tăng tốc suy luận."
        ),
        common_misconceptions_traps=[
            RubricTrap(
                trap_id="M1",
                trap="Cho rằng LoRA giúp mô hình suy luận nhanh hơn rõ rệt sau khi gộp.",
                penalty=2.0,
                critical=False,
            ),
            RubricTrap(
                trap_id="M2",
                trap="Cho rằng LoRA cập nhật toàn bộ trọng số gốc trong lúc huấn luyện.",
                penalty=3.0,
                critical=True,
            ),
        ],
        must_have_keys=[
            RubricKey(
                key_id="K1",
                key="Dùng hai ma trận hạng thấp để xấp xỉ phần cập nhật trọng số.",
                points=4.0,
            ),
            RubricKey(
                key_id="K2",
                key="Giữ nguyên và đóng băng ma trận trọng số tiền huấn luyện.",
                points=3.0,
            ),
            RubricKey(
                key_id="K3",
                key="Gộp trọng số sau huấn luyện giúp không phát sinh độ trễ suy luận thêm.",
                points=3.0,
            ),
        ],
        provenance="generated",
        source_question_id=None,
    )


def _make_fix_rubric() -> SealedRubric:
    """Tạo SealedRubric đầy đủ T1..T5 khớp FIX."""

    def _simple_topic(topic_id: str, *, reviewed: bool = False) -> TopicRubric:
        return TopicRubric(
            topic_id=topic_id,
            core_technical_truth=f"Sự thật kỹ thuật cốt lõi chuẩn cho chủ đề {topic_id}.",
            common_misconceptions_traps=[],
            must_have_keys=[
                RubricKey(
                    key_id="K1", key=f"Ý cốt lõi thứ nhất của chủ đề {topic_id}.", points=5.0
                ),
                RubricKey(key_id="K2", key=f"Ý cốt lõi thứ hai của chủ đề {topic_id}.", points=5.0),
            ],
            provenance="reviewed" if reviewed else "generated",
            source_question_id="pytorch_autograd_01" if reviewed else None,
        )

    return SealedRubric(
        session_id="sess_test_01",
        topic_rubrics=[
            _simple_topic("T1"),
            _make_fix_t2_rubric(),
            _simple_topic("T3", reviewed=True),
            _simple_topic("T4"),
            _simple_topic("T5"),
        ],
        product_thinking=ProductThinkingRubric(
            criteria=[
                "Cân nhắc người dùng cuối",
                "Đo lường thành công bằng metric cụ thể",
            ]
        ),
    )


def _key(key_id: str, matched: bool) -> KeyVerdict:
    """Tạo KeyVerdict nhanh cho unit test tính điểm."""
    if matched:
        return KeyVerdict(
            key_id=key_id,
            turn_id="t3",
            evidence_quote="dùng LoRA rank 8 để fine-tune",
            matched=True,
        )
    return KeyVerdict(key_id=key_id, turn_id=None, evidence_quote=None, matched=False)


def _trap(
    trap_id: str,
    *,
    triggered: bool,
    self_corrected: bool = False,
    defended_after_probe: bool = False,
) -> TrapVerdict:
    """Tạo TrapVerdict nhanh kèm bằng chứng hợp lệ khi cần."""
    if not triggered:
        return TrapVerdict(
            trap_id=trap_id,
            turn_id=None,
            evidence_quote=None,
            triggered=False,
        )
    if self_corrected or defended_after_probe:
        return TrapVerdict(
            trap_id=trap_id,
            turn_id="t3",
            evidence_quote="LoRA làm mô hình suy luận nhanh hơn.",
            triggered=True,
            followup_turn_id="t4",
            followup_quote="À em nhầm, tốc độ suy luận gần như giữ nguyên.",
            self_corrected=self_corrected,
            defended_after_probe=defended_after_probe,
        )
    return TrapVerdict(
        trap_id=trap_id,
        turn_id="t3",
        evidence_quote="LoRA làm mô hình suy luận nhanh hơn.",
        triggered=True,
    )


def _score_result(topic_id: str, score: float) -> TopicScoreResult:
    """Tạo TopicScoreResult giả hợp lệ với gained=score, lost=0."""
    return TopicScoreResult(
        topic_id=topic_id,
        score=score,
        gained=score,
        lost=0.0,
        capped_by_critical=False,
        matched_key_ids=["K1"] if score > 0 else [],
        triggered_trap_ids=[],
        provenance="generated",
    )


def test_scoring_module_has_no_io_or_async_imports() -> None:
    """scoring.py chỉ tính toán thuần, không import src.ports, src.adapters hay asyncio."""
    scoring_path: Path = PROJECT_ROOT / "src" / "agent1_evaluator" / "scoring.py"
    tree = ast.parse(scoring_path.read_text(encoding="utf-8"), filename=str(scoring_path))
    banned_prefixes = ("src.ports", "src.adapters", "asyncio")

    imported: list[str] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imported.extend(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            imported.append(node.module)

    for mod in imported:
        assert not any(mod == b or mod.startswith(f"{b}.") for b in banned_prefixes), mod


def test_group_for_stage_and_scoring_constants() -> None:
    """Kiểm tra ánh xạ stage -> nhóm và các hằng số trọng số/phạt/chặn."""
    expected: dict[Stage, str | None] = {
        "intro_project": None,
        "project_deep_dive": "project",
        "skills": "skills_technical",
        "technical": "skills_technical",
        "jd_gap": "jd_gap",
        "scenario": "scenario",
    }
    for stage, group in expected.items():
        assert group_for_stage(stage) == group
    assert "intro_project" not in STAGE_GROUPS
    assert {
        "project": pytest.approx(0.30),
        "skills_technical": pytest.approx(0.40),
        "jd_gap": pytest.approx(0.15),
        "scenario": pytest.approx(0.15),
    } == GROUP_WEIGHTS
    assert pytest.approx(0.5) == SELF_CORRECTED_PENALTY
    assert pytest.approx(5.0) == CRITICAL_DEFENDED_CAP


def test_topic_score_all_keys_matched_no_traps() -> None:
    """Đủ K1, K2, K3 và không dính bẫy cho điểm tuyệt đối 10.0."""
    rubric = _make_fix_t2_rubric()
    judgement = TopicJudgement(
        topic_id="T2",
        key_verdicts=[_key("K1", True), _key("K2", True), _key("K3", True)],
        trap_verdicts=[_trap("M1", triggered=False), _trap("M2", triggered=False)],
    )
    res = topic_score(rubric, judgement)
    assert res.score == pytest.approx(10.0, abs=1e-9)
    assert res.gained == pytest.approx(10.0, abs=1e-9)
    assert res.lost == pytest.approx(0.0, abs=1e-9)
    assert res.capped_by_critical is False
    assert res.matched_key_ids == ["K1", "K2", "K3"]
    assert res.triggered_trap_ids == []
    assert res.provenance == "generated"


def test_topic_score_partial_keys_and_non_critical_trap() -> None:
    """K1, K2 đạt (7.0) và dính bẫy M1 không critical (-2.0) cho 5.0 điểm."""
    rubric = _make_fix_t2_rubric()
    judgement = TopicJudgement(
        topic_id="T2",
        key_verdicts=[_key("K1", True), _key("K2", True), _key("K3", False)],
        trap_verdicts=[_trap("M1", triggered=True), _trap("M2", triggered=False)],
    )
    res = topic_score(rubric, judgement)
    assert res.gained == pytest.approx(7.0, abs=1e-9)
    assert res.lost == pytest.approx(2.0, abs=1e-9)
    assert res.score == pytest.approx(5.0, abs=1e-9)
    assert res.capped_by_critical is False
    assert res.matched_key_ids == ["K1", "K2"]
    assert res.triggered_trap_ids == ["M1"]


def test_topic_score_clamps_floor_at_zero() -> None:
    """K1 đạt (4.0) nhưng dính M1 + M2 (lost 5.0) phải kẹp sàn về 0.0."""
    rubric = _make_fix_t2_rubric()
    judgement = TopicJudgement(
        topic_id="T2",
        key_verdicts=[_key("K1", True), _key("K2", False), _key("K3", False)],
        trap_verdicts=[_trap("M1", triggered=True), _trap("M2", triggered=True)],
    )
    res = topic_score(rubric, judgement)
    assert res.gained == pytest.approx(4.0, abs=1e-9)
    assert res.lost == pytest.approx(5.0, abs=1e-9)
    assert res.score == pytest.approx(0.0, abs=1e-9)
    assert res.capped_by_critical is False


def test_topic_score_self_corrected_non_critical_trap() -> None:
    """Đủ key và dính M1 nhưng tự sửa chỉ bị trừ 0.5 -> 9.5 điểm."""
    rubric = _make_fix_t2_rubric()
    judgement = TopicJudgement(
        topic_id="T2",
        key_verdicts=[_key("K1", True), _key("K2", True), _key("K3", True)],
        trap_verdicts=[
            _trap("M1", triggered=True, self_corrected=True),
            _trap("M2", triggered=False),
        ],
    )
    res = topic_score(rubric, judgement)
    assert res.gained == pytest.approx(10.0, abs=1e-9)
    assert res.lost == pytest.approx(0.5, abs=1e-9)
    assert res.score == pytest.approx(9.5, abs=1e-9)
    assert res.capped_by_critical is False


def test_topic_score_critical_trap_defended_caps_at_five() -> None:
    """Đủ key nhưng bảo vệ M2 critical sau hỏi vặn: 10 - 3 = 7 bị chặn xuống 5.0."""
    rubric = _make_fix_t2_rubric()
    judgement = TopicJudgement(
        topic_id="T2",
        key_verdicts=[_key("K1", True), _key("K2", True), _key("K3", True)],
        trap_verdicts=[
            _trap("M1", triggered=False),
            _trap("M2", triggered=True, defended_after_probe=True),
        ],
    )
    res = topic_score(rubric, judgement)
    assert res.gained == pytest.approx(10.0, abs=1e-9)
    assert res.lost == pytest.approx(3.0, abs=1e-9)
    assert res.score == pytest.approx(5.0, abs=1e-9)
    assert res.capped_by_critical is True


def test_topic_score_critical_trap_self_corrected_not_capped() -> None:
    """Đủ key, dính M2 critical nhưng tự sửa sau hỏi vặn: chỉ trừ 0.5 và không chặn 5.0."""
    rubric = _make_fix_t2_rubric()
    judgement = TopicJudgement(
        topic_id="T2",
        key_verdicts=[_key("K1", True), _key("K2", True), _key("K3", True)],
        trap_verdicts=[
            _trap("M1", triggered=False),
            _trap("M2", triggered=True, self_corrected=True),
        ],
    )
    res = topic_score(rubric, judgement)
    assert res.lost == pytest.approx(0.5, abs=1e-9)
    assert res.score == pytest.approx(9.5, abs=1e-9)
    assert res.capped_by_critical is False


def test_topic_score_non_critical_trap_defended_not_capped() -> None:
    """Bảo vệ bẫy không critical (M1) bị phạt đủ 2.0 nhưng không bị chặn 5.0."""
    rubric = _make_fix_t2_rubric()
    judgement = TopicJudgement(
        topic_id="T2",
        key_verdicts=[_key("K1", True), _key("K2", True), _key("K3", True)],
        trap_verdicts=[
            _trap("M1", triggered=True, defended_after_probe=True),
            _trap("M2", triggered=False),
        ],
    )
    res = topic_score(rubric, judgement)
    assert res.lost == pytest.approx(2.0, abs=1e-9)
    assert res.score == pytest.approx(8.0, abs=1e-9)
    assert res.capped_by_critical is False


def test_topic_score_critical_defended_below_five_keeps_cap_flag() -> None:
    """Khi điểm vốn <= 5.0 nhưng có M2 critical bảo vệ sau hỏi vặn, capped_by_critical vẫn True."""
    rubric = _make_fix_t2_rubric()
    judgement = TopicJudgement(
        topic_id="T2",
        key_verdicts=[_key("K1", True), _key("K2", False), _key("K3", False)],
        trap_verdicts=[
            _trap("M1", triggered=False),
            _trap("M2", triggered=True, defended_after_probe=True),
        ],
    )
    res = topic_score(rubric, judgement)
    assert res.score == pytest.approx(1.0, abs=1e-9)
    assert res.capped_by_critical is True


def test_topic_score_missing_verdicts_and_rubric_order() -> None:
    """Thiếu verdict coi như chưa đạt/chưa dính; id trả về giữ đúng thứ tự trong rubric."""
    rubric = _make_fix_rubric().rubric_for("T3")
    assert rubric.provenance == "reviewed"

    t2_rubric = _make_fix_t2_rubric()
    judgement = TopicJudgement(
        topic_id="T2",
        key_verdicts=[_key("K2", True), _key("K1", True)],
        trap_verdicts=[_trap("M2", triggered=True)],
    )
    res = topic_score(t2_rubric, judgement)
    assert res.gained == pytest.approx(7.0, abs=1e-9)
    assert res.lost == pytest.approx(3.0, abs=1e-9)
    assert res.score == pytest.approx(4.0, abs=1e-9)
    assert res.matched_key_ids == ["K1", "K2"]
    assert res.triggered_trap_ids == ["M2"]

    t3_res = topic_score(
        rubric,
        TopicJudgement(topic_id="T3", key_verdicts=[_key("K1", True)], trap_verdicts=[]),
    )
    assert t3_res.provenance == "reviewed"


def test_topic_score_rejects_mismatched_topic_or_unknown_ids() -> None:
    """topic_score raise ValueError khi sai topic_id hoặc chứa key_id/trap_id ngoài rubric."""
    rubric = _make_fix_t2_rubric()

    with pytest.raises(ValueError):
        topic_score(rubric, TopicJudgement(topic_id="T3", key_verdicts=[], trap_verdicts=[]))

    with pytest.raises(ValueError):
        topic_score(
            rubric,
            TopicJudgement(topic_id="T2", key_verdicts=[_key("K9", True)], trap_verdicts=[]),
        )

    with pytest.raises(ValueError):
        topic_score(
            rubric,
            TopicJudgement(
                topic_id="T2", key_verdicts=[], trap_verdicts=[_trap("M9", triggered=True)]
            ),
        )


def test_aggregate_scores_renormalizes_when_group_missing() -> None:
    """Bỏ qua nhóm không có chủ đề được chấm (jd_gap) và chuẩn hóa lại trọng số phần còn lại."""
    topic_stages: dict[str, Stage] = {
        "T1": "project_deep_dive",
        "T2": "technical",
        "T3": "skills",
        "T4": "scenario",
        "T5": "jd_gap",
    }
    scores = [
        _score_result("T1", 8.0),
        _score_result("T2", 6.0),
        _score_result("T3", 4.0),
        _score_result("T4", 7.0),
    ]
    overall, groups = aggregate_scores(scores, topic_stages)

    assert [g.group for g in groups] == ["project", "skills_technical", "jd_gap", "scenario"]
    by_group = {g.group: g for g in groups}
    assert by_group["project"].score == pytest.approx(8.0, abs=1e-9)
    assert by_group["skills_technical"].score == pytest.approx(5.0, abs=1e-9)
    assert by_group["skills_technical"].topic_ids == ["T2", "T3"]
    assert by_group["jd_gap"].score is None
    assert by_group["jd_gap"].effective_weight == pytest.approx(0.0, abs=1e-9)
    assert by_group["jd_gap"].topic_ids == []
    assert by_group["scenario"].score == pytest.approx(7.0, abs=1e-9)
    assert sum(g.effective_weight for g in groups) == pytest.approx(1.0, abs=1e-9)
    assert overall == pytest.approx(5.45 / 0.85, abs=1e-9)


def test_aggregate_scores_all_four_groups_present() -> None:
    """Có đủ 4 nhóm (thêm T5 = 6.0) thì overall = 2.4 + 2.0 + 0.9 + 1.05 = 6.35."""
    topic_stages: dict[str, Stage] = {
        "T1": "project_deep_dive",
        "T2": "technical",
        "T3": "skills",
        "T4": "scenario",
        "T5": "jd_gap",
    }
    scores = [
        _score_result("T1", 8.0),
        _score_result("T2", 6.0),
        _score_result("T3", 4.0),
        _score_result("T4", 7.0),
        _score_result("T5", 6.0),
    ]
    overall, groups = aggregate_scores(scores, topic_stages)
    assert overall == pytest.approx(6.35, abs=1e-9)
    assert sum(g.effective_weight for g in groups) == pytest.approx(1.0, abs=1e-9)


def test_aggregate_scores_empty_returns_none_and_four_empty_groups() -> None:
    """Không có chủ đề nào được chấm trả về overall=None và 4 nhóm score=None."""
    overall, groups = aggregate_scores([], {"T1": "project_deep_dive"})
    assert overall is None
    assert [g.group for g in groups] == ["project", "skills_technical", "jd_gap", "scenario"]
    assert all(g.score is None and g.effective_weight == 0.0 and g.topic_ids == [] for g in groups)


def test_aggregate_scores_rejects_intro_missing_or_duplicate_topic() -> None:
    """aggregate_scores raise ValueError khi thiếu stage, stage=intro_project, trùng topic_id."""
    with pytest.raises(ValueError):
        aggregate_scores([_score_result("T1", 8.0)], {})

    with pytest.raises(ValueError):
        aggregate_scores([_score_result("T1", 8.0)], {"T1": "intro_project"})

    with pytest.raises(ValueError):
        aggregate_scores(
            [_score_result("T1", 8.0), _score_result("T1", 6.0)],
            {"T1": "technical"},
        )


def test_jd_match_map_statuses_boundary_and_order() -> None:
    """Kiểm đủ 4 trạng thái khớp JD, biên >= 7.0 và giữ thứ tự plan.jd_requirements."""
    plan = _make_fix_plan(include_r1_on_t1=False)
    entries = jd_match_map(plan, [_score_result("T2", 6.0)], strong_min_score=7.0)
    assert [e.jd_requirement_id for e in entries] == ["R1", "R2", "R3"]
    assert entries[0].status == "weak"
    assert entries[0].score == pytest.approx(6.0, abs=1e-9)
    assert entries[0].topic_ids == ["T2"]
    assert entries[1].status == "not_in_profile"
    assert entries[1].score is None
    assert entries[2].status == "not_asked"
    assert entries[2].score is None

    # Thêm R1 vào T1=8.0 -> trung bình (8.0 + 6.0) / 2 = 7.0 -> strong (biên >=).
    plan_with_r1_on_t1 = _make_fix_plan(include_r1_on_t1=True)
    entries_strong = jd_match_map(
        plan_with_r1_on_t1,
        [_score_result("T1", 8.0), _score_result("T2", 6.0)],
        strong_min_score=7.0,
    )
    assert entries_strong[0].status == "strong"
    assert entries_strong[0].score == pytest.approx(7.0, abs=1e-9)
    assert entries_strong[0].topic_ids == ["T1", "T2"]

    # Yêu cầu evidenced_in_profile=True có chủ đề phủ nhưng chủ đề đó chưa được chấm -> not_asked.
    plan_r3_unasked = plan.model_copy(
        update={
            "topics": [
                *plan.topics[:-1],
                TopicPublic(
                    topic_id="T5",
                    name="Đánh giá F1-score",
                    stage="jd_gap",
                    difficulty_tier="fundamental",
                    jd_requirement_ids=["R2", "R3"],
                    seed_question="Khi nào ưu tiên F1-score thay cho accuracy?",
                ),
            ]
        }
    )
    entries_unasked = jd_match_map(
        plan_r3_unasked, [_score_result("T2", 6.0)], strong_min_score=7.0
    )
    assert entries_unasked[2].status == "not_asked"
    assert entries_unasked[2].topic_ids == []


def test_group_score_and_jd_match_entry_validators() -> None:
    """GroupScore và JdMatchEntry kiểm tra nhất quán giữa score, topic_ids, weight và status."""
    valid_group = GroupScore(
        group="project",
        nominal_weight=0.3,
        effective_weight=0.0,
        score=None,
        topic_ids=[],
    )
    assert valid_group.score is None

    for bad_group in (
        {
            "group": "project",
            "nominal_weight": 0.3,
            "effective_weight": 0.3,
            "score": None,
            "topic_ids": [],
        },
        {
            "group": "project",
            "nominal_weight": 0.3,
            "effective_weight": 0.0,
            "score": 8.0,
            "topic_ids": ["T1"],
        },
        {
            "group": "project",
            "nominal_weight": 0.3,
            "effective_weight": 0.3,
            "score": 8.0,
            "topic_ids": [],
        },
    ):
        with pytest.raises(ValidationError):
            GroupScore.model_validate(bad_group)

    valid_match = JdMatchEntry(
        jd_requirement_id="R1",
        summary="Fine-tune LLM bằng LoRA",
        importance="must",
        status="not_asked",
        topic_ids=[],
        score=None,
    )
    assert valid_match.status == "not_asked"

    for bad_match in (
        {
            "jd_requirement_id": "R1",
            "summary": "Fine-tune LLM bằng LoRA",
            "importance": "must",
            "status": "strong",
            "topic_ids": [],
            "score": None,
        },
        {
            "jd_requirement_id": "R1",
            "summary": "Fine-tune LLM bằng LoRA",
            "importance": "must",
            "status": "not_asked",
            "topic_ids": ["T2"],
            "score": 6.0,
        },
    ):
        with pytest.raises(ValidationError):
            JdMatchEntry.model_validate(bad_match)


_ALL_SCORE_GROUPS: tuple[str, ...] = ("project", "skills_technical", "jd_gap", "scenario")
_GROUP_STAGE_TOPICS: dict[str, list[tuple[str, Stage]]] = {
    "project": [("T1", "project_deep_dive")],
    "skills_technical": [("T2", "technical"), ("T3", "skills")],
    "jd_gap": [("T5", "jd_gap")],
    "scenario": [("T4", "scenario")],
}
_NON_EMPTY_GROUP_SUBSETS: list[tuple[str, ...]] = [
    subset
    for size in range(1, len(_ALL_SCORE_GROUPS) + 1)
    for subset in combinations(_ALL_SCORE_GROUPS, size)
]


@pytest.mark.parametrize("active_groups", _NON_EMPTY_GROUP_SUBSETS, ids=lambda g: "+".join(g))
def test_aggregate_scores_all_ten_for_every_non_empty_group_subset(
    active_groups: tuple[str, ...],
) -> None:
    """Mọi tập con khác rỗng của 4 nhóm với mọi chủ đề 10.0 cho overall == 10.0 và <= 10."""
    topic_stages: dict[str, Stage] = {
        tid: stage for pairs in _GROUP_STAGE_TOPICS.values() for tid, stage in pairs
    }
    scores = [
        _score_result(tid, 10.0) for group in active_groups for tid, _ in _GROUP_STAGE_TOPICS[group]
    ]

    overall, groups = aggregate_scores(scores, topic_stages)

    assert overall is not None
    assert overall <= 10.0
    assert overall == 10.0
    active_set = set(active_groups)
    for g in groups:
        if g.group in active_set:
            assert g.score is not None
            assert g.score <= 10.0
            assert g.score == 10.0
        else:
            assert g.score is None

    report = EvaluationReport(
        session_id="sess_test_01",
        language="vi",
        overall_score=overall,
        group_scores=groups,
        topics=[],
        jd_match=[],
        strengths=["Trả lời chính xác toàn bộ nội dung kỹ thuật."],
        weaknesses=[],
        improvement_plan=["Tiếp tục duy trì độ chính xác khi trình bày."],
        product_thinking=ProductThinkingReport(
            criteria=[],
            observed_count=0,
            summary="Tóm tắt đánh giá tư duy sản phẩm đủ dài.",
        ),
        style=StyleReport(feedback=[], star_rewrites=[]),
        disclaimer="Kết quả này chỉ mang tính huấn luyện tham khảo, không đảm bảo tuyển dụng.",
        versions=ReportVersions(prompts={"judge": "judge-v1"}, models={}, bank_version="v1"),
    )
    assert report.overall_score == 10.0


@pytest.mark.parametrize("active_groups", _NON_EMPTY_GROUP_SUBSETS, ids=lambda g: "+".join(g))
def test_aggregate_scores_all_zero_for_every_non_empty_group_subset(
    active_groups: tuple[str, ...],
) -> None:
    """Mọi tập con khác rỗng của 4 nhóm với mọi chủ đề 0.0 cho overall == 0.0."""
    topic_stages: dict[str, Stage] = {
        tid: stage for pairs in _GROUP_STAGE_TOPICS.values() for tid, stage in pairs
    }
    scores = [
        _score_result(tid, 0.0) for group in active_groups for tid, _ in _GROUP_STAGE_TOPICS[group]
    ]

    overall, groups = aggregate_scores(scores, topic_stages)

    assert overall is not None
    assert overall >= 0.0
    assert overall == 0.0
    active_set = set(active_groups)
    for g in groups:
        if g.group in active_set:
            assert g.score == 0.0
        else:
            assert g.score is None
