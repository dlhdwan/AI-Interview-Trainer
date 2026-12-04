"""Unit tests cho các schema công khai trong `src.schemas.public`."""

import json
import re
from datetime import UTC, datetime, timedelta
from typing import get_args

import pytest
from pydantic import ValidationError

from src.schemas.public import (
    JD_REQUIREMENT_ID_PATTERN,
    MAX_PROBES_PER_MAIN_QUESTION,
    REVIEWED_STATUS,
    SEEDED_STAGES,
    TOPIC_ID_PATTERN,
    TURN_ID_PATTERN,
    UNSCORED_STAGES,
    CandidateInput,
    InterviewTurn,
    IsolatedInterviewSessionState,
    JdCoverageEntry,
    JdRequirement,
    PlanTopic,
    ProbingPattern,
    ProbingPatternBank,
    ProbingTemplate,
    PublicInterviewPlan,
    ReviewInfo,
    SourceRef,
    Stage,
    StageGoal,
    StagePlan,
    TermCorrection,
    Topic,
    TopicProgress,
    TopicPublic,
    Transcript,
)


def _valid_pattern_payload(**overrides: object) -> dict[str, object]:
    """Tạo dữ liệu hợp lệ tối thiểu cho một ProbingPattern."""
    payload: dict[str, object] = {
        "id": "leakage_split_check",
        "category": "data_leakage",
        "intent": "Kiểm tra cách ứng viên chia tập dữ liệu trước khi tiền xử lý.",
        "review_status": "draft",
        "reviewed_by": None,
        "reviewed_at": None,
        "templates": [
            {
                "lang": "vi",
                "text": "Trong dự án này, bạn thực hiện bước chuẩn hóa dữ liệu ở thời điểm nào?",
            },
            {
                "lang": "en",
                "text": "At what point in your pipeline did you fit the feature scaler?",
            },
        ],
    }
    payload.update(overrides)
    return payload


def test_reviewed_status_constant_matches_decision() -> None:
    """Hằng REVIEWED_STATUS mang giá trị 'reviewed' theo quyết định đã chốt."""
    assert REVIEWED_STATUS == "reviewed"


def test_probing_pattern_valid_with_vi_and_en_templates() -> None:
    """ProbingPattern hợp lệ khi có đủ tối thiểu 1 template tiếng Việt và 1 tiếng Anh."""
    pattern = ProbingPattern.model_validate(_valid_pattern_payload())

    assert pattern.id == "leakage_split_check"
    assert pattern.category == "data_leakage"
    assert pattern.review_status == "draft"
    assert len(pattern.templates) == 2


def test_probing_pattern_rejects_only_english_templates() -> None:
    """Báo lỗi khi ProbingPattern chỉ có template tiếng Anh mà thiếu tiếng Việt."""
    payload = _valid_pattern_payload(
        templates=[
            {"lang": "en", "text": "How did you split train and test sets in this project?"},
            {"lang": "en", "text": "Did any preprocessing happen before splitting the data?"},
        ]
    )
    with pytest.raises(ValidationError):
        ProbingPattern.model_validate(payload)


def test_probing_pattern_rejects_only_vietnamese_templates() -> None:
    """Báo lỗi khi ProbingPattern chỉ có template tiếng Việt mà thiếu tiếng Anh."""
    payload = _valid_pattern_payload(
        templates=[
            {"lang": "vi", "text": "Bạn đã chọn mô hình baseline nào trước khi tinh chỉnh?"},
            {"lang": "vi", "text": "Vì sao bạn không dùng mô hình đơn giản hơn ở bước đầu?"},
        ]
    )
    with pytest.raises(ValidationError):
        ProbingPattern.model_validate(payload)


@pytest.mark.parametrize(
    "forbidden_field",
    [
        {"must_have_keys": [{"key": "fit on train only", "points": 10.0}]},
        {"expected_answer": "Fit scaler only on training split."},
        {"core_technical_truth": "Fitting on full dataset leaks test distribution."},
        {"red_flags": [{"trap": "scale before split", "penalty": 2.0}]},
    ],
)
def test_probing_pattern_forbids_rubric_or_extra_fields(
    forbidden_field: dict[str, object],
) -> None:
    """ProbingPattern cấu hình extra='forbid', chặn mọi trường rubric hoặc trường lạ."""
    payload = _valid_pattern_payload(**forbidden_field)
    with pytest.raises(ValidationError):
        ProbingPattern.model_validate(payload)


def test_probing_pattern_rejects_invalid_category() -> None:
    """Báo lỗi khi category nằm ngoài tập ProbingCategory cho phép."""
    with pytest.raises(ValidationError):
        ProbingPattern.model_validate(_valid_pattern_payload(category="other"))


def test_probing_pattern_rejects_invalid_id_format() -> None:
    """Báo lỗi khi id chứa ký tự hoa hoặc dấu gạch ngang ngoài pattern cho phép."""
    with pytest.raises(ValidationError):
        ProbingPattern.model_validate(_valid_pattern_payload(id="Invalid-ID"))


def test_probing_pattern_review_status_validation() -> None:
    """Trạng thái 'reviewed' bắt buộc có reviewed_by và reviewed_at; cấm 'approved'."""
    with pytest.raises(ValidationError):
        ProbingPattern.model_validate(_valid_pattern_payload(review_status="approved"))

    with pytest.raises(ValidationError):
        ProbingPattern.model_validate(
            _valid_pattern_payload(
                review_status=REVIEWED_STATUS,
                reviewed_by=None,
                reviewed_at=datetime.now(UTC),
            )
        )

    with pytest.raises(ValidationError):
        ProbingPattern.model_validate(
            _valid_pattern_payload(
                review_status=REVIEWED_STATUS,
                reviewed_by="reviewer_a",
                reviewed_at=None,
            )
        )

    reviewed = ProbingPattern.model_validate(
        _valid_pattern_payload(
            review_status=REVIEWED_STATUS,
            reviewed_by="reviewer_a",
            reviewed_at=datetime.now(UTC),
        )
    )
    assert reviewed.review_status == REVIEWED_STATUS


def test_probing_template_forbids_extra_fields_and_invalid_lang() -> None:
    """ProbingTemplate chặn trường lạ và ngôn ngữ ngoài vi/en."""
    with pytest.raises(ValidationError):
        ProbingTemplate.model_validate(
            {
                "lang": "vi",
                "text": "Bạn đo lường độ trễ thực tế của hệ thống như thế nào?",
                "key": "latency",
            }
        )

    with pytest.raises(ValidationError):
        ProbingTemplate.model_validate(
            {"lang": "fr", "text": "Comment mesurez-vous la latence du modèle?"}
        )


def test_probing_pattern_bank_rejects_duplicate_ids() -> None:
    """ProbingPatternBank báo lỗi khi có hai pattern trùng id."""
    p1 = _valid_pattern_payload(id="dup_pattern")
    p2 = _valid_pattern_payload(id="dup_pattern", category="model_baseline")

    with pytest.raises(ValidationError):
        ProbingPatternBank.model_validate({"schema_version": 1, "patterns": [p1, p2]})


@pytest.mark.parametrize("label", ["Q12", "Q?", None])
def test_source_ref_accepts_valid_question_labels(label: str | None) -> None:
    """SourceRef chấp nhận nhãn Q<số>, Q? hoặc None và bất biến (frozen)."""
    ref = SourceRef(file="AI_Engineer_Interview_Notes.pdf", page=3, question_label=label)

    assert ref.page == 3
    assert ref.question_label == label
    with pytest.raises(ValidationError):
        ref.page = 4  # type: ignore[misc]


@pytest.mark.parametrize("bad_label", ["12", "Q", "q12", "Q-1"])
def test_source_ref_rejects_invalid_question_labels(bad_label: str) -> None:
    """SourceRef báo lỗi khi question_label không khớp ^Q(\\d+|\\?)$."""
    with pytest.raises(ValidationError):
        SourceRef(file="AI_Engineer_Interview_Notes.pdf", page=1, question_label=bad_label)


def test_source_ref_rejects_non_positive_page_and_extra_fields() -> None:
    """SourceRef yêu cầu page >= 1 và cấm trường lạ."""
    with pytest.raises(ValidationError):
        SourceRef(file="AI_Engineer_Interview_Notes.pdf", page=0)

    with pytest.raises(ValidationError):
        SourceRef.model_validate(
            {"file": "AI_Engineer_Interview_Notes.pdf", "page": 1, "extra_field": "x"}
        )


@pytest.mark.parametrize("blank_reviewer", ["", "   ", "\t\n "])
def test_review_info_rejects_whitespace_only_reviewed_by(blank_reviewer: str) -> None:
    """Mục 13: reviewed_by chỉ chứa khoảng trắng bị từ chối khi review_status='reviewed'."""
    now = datetime.now(UTC)
    with pytest.raises(ValidationError):
        ReviewInfo(review_status=REVIEWED_STATUS, reviewed_by=blank_reviewer, reviewed_at=now)

    with pytest.raises(ValidationError):
        ProbingPattern.model_validate(
            _valid_pattern_payload(
                review_status=REVIEWED_STATUS,
                reviewed_by=blank_reviewer,
                reviewed_at=now,
            )
        )


_BASE_TIME = datetime(2026, 11, 22, 10, 0, tzinfo=UTC)


def _valid_candidate_input_payload(**overrides: object) -> dict[str, object]:
    """Tạo dữ liệu hợp lệ tối thiểu cho CandidateInput (dữ liệu giả, đã ẩn PII)."""
    payload: dict[str, object] = {
        "jd_text": "Tuyển thực tập sinh AI/ML có kiến thức học máy, PyTorch và xây dựng RAG.",
        "cv_projects": [
            "Dự án phân loại văn bản tiếng Việt dùng PyTorch và đánh giá bằng F1 trên tập test."
        ],
    }
    payload.update(overrides)
    return payload


def _valid_jd_requirement_payload(req_id: str = "R1", **overrides: object) -> dict[str, object]:
    """Tạo dữ liệu hợp lệ tối thiểu cho JdRequirement."""
    payload: dict[str, object] = {
        "id": req_id,
        "summary": "Hiểu cơ chế chia tập và tránh rò rỉ dữ liệu.",
        "evidence": "Kinh nghiệm xử lý dữ liệu học máy và phòng tránh data leakage.",
        "topic": "ML_Fundamentals",
        "difficulty_tier": "fundamental",
        "importance": "must",
    }
    payload.update(overrides)
    return payload


def _valid_stage_goals(
    *,
    omit_stage: str | None = None,
    duplicate_stage: str | None = None,
    unseeded_stage: str | None = None,
) -> list[dict[str, object]]:
    """Tạo danh sách StageGoal giả theo 6 giai đoạn chuẩn."""
    base_goals: list[dict[str, object]] = [
        {
            "stage": "intro_project",
            "objective": ("Giới thiệu ngắn gọn bản thân và tổng quan dự án bằng tiếng Anh."),
            "seed_question": (
                "Could you briefly introduce yourself and walk me through your project?"
            ),
        },
        {
            "stage": "project_deep_dive",
            "objective": "Đào sâu dữ liệu, mô hình, loss và lỗi thực tế trong dự án.",
            "seed_question": None,
        },
        {
            "stage": "skills",
            "objective": "Kiểm tra các kỹ năng ứng viên tự khai trong hồ sơ.",
            "seed_question": "Bạn đã dùng PyTorch để debug quá trình huấn luyện như thế nào?",
        },
        {
            "stage": "technical",
            "objective": "Đánh giá kiến thức nền tảng và nâng cao theo JD.",
            "seed_question": None,
        },
        {
            "stage": "jd_gap",
            "objective": "Bổ sung các yêu cầu JD chưa có câu trả lời ở các bước trước.",
            "seed_question": None,
        },
        {
            "stage": "scenario",
            "objective": "Đánh giá khả năng xử lý tình huống triển khai thực tế.",
            "seed_question": "Khi dữ liệu sản phẩm bị nhiễu nhãn 15%, bạn xử lý ra sao?",
        },
    ]
    goals: list[dict[str, object]] = []
    for item in base_goals:
        stage_name = str(item["stage"])
        if stage_name == omit_stage:
            continue
        entry = dict(item)
        if stage_name == unseeded_stage:
            entry["seed_question"] = None
        goals.append(entry)
        if stage_name == duplicate_stage:
            goals.append(dict(entry))
    return goals


def _valid_stage_plan_payload(**overrides: object) -> dict[str, object]:
    """Tạo dữ liệu hợp lệ cho StagePlan."""
    payload: dict[str, object] = {
        "goals": _valid_stage_goals(),
        "projects": ["Hệ thống phân loại tài liệu nội bộ dùng mô hình nhẹ."],
        "skills": ["PyTorch", "scikit-learn"],
    }
    payload.update(overrides)
    return payload


def _valid_topic_public_payload(topic_id: str = "T1", **overrides: object) -> dict[str, object]:
    """Tạo dữ liệu hợp lệ tối thiểu cho TopicPublic."""
    payload: dict[str, object] = {
        "topic_id": topic_id,
        "name": "Phòng tránh Data Leakage",
        "stage": "technical",
        "difficulty_tier": "fundamental",
        "jd_requirement_ids": ["R1"],
        "seed_question": "Data leakage xảy ra khi nào trong quy trình tiền xử lý?",
        "probe_hints": ["Hỏi sâu về thời điểm fit bộ chuẩn hóa đặc trưng."],
    }
    payload.update(overrides)
    return payload


def _valid_public_plan_payload(**overrides: object) -> dict[str, object]:
    """Tạo dữ liệu hợp lệ cho PublicInterviewPlan với 2 yêu cầu JD và 2 chủ đề."""
    payload: dict[str, object] = {
        "technical_language": "vi",
        "jd_requirements": [
            _valid_jd_requirement_payload("R1"),
            _valid_jd_requirement_payload(
                "R2",
                summary="Hiểu kiến trúc RAG kết hợp tìm kiếm dày và thưa.",
                evidence="Có kiến thức về GenAI và hệ thống RAG.",
                topic="GenAI_RAG_Agents",
                difficulty_tier="advanced",
                importance="nice",
            ),
        ],
        "stage_plan": _valid_stage_plan_payload(),
        "topics": [
            _valid_topic_public_payload("T1", jd_requirement_ids=["R1"]),
            _valid_topic_public_payload(
                "T2",
                name="Thiết kế hệ thống RAG",
                stage="scenario",
                difficulty_tier="advanced",
                jd_requirement_ids=["R2"],
                seed_question=(
                    "Nếu truy xuất RAG bỏ sót từ khóa chuyên ngành, bạn cải thiện ra sao?"
                ),
                probe_hints=["Đào sâu về tìm kiếm kết hợp và chuẩn hóa thứ hạng."],
            ),
        ],
        "glossary": ["PyTorch", "LoRA", "RAG"],
    }
    payload.update(overrides)
    return payload


def _valid_turn_payload(turn_id: str = "turn_1", **overrides: object) -> dict[str, object]:
    """Tạo dữ liệu hợp lệ cho một InterviewTurn."""
    payload: dict[str, object] = {
        "turn_id": turn_id,
        "stage": "technical",
        "topic_id": "T1",
        "kind": "main",
        "main_question_index": 1,
        "probe_type": None,
        "question": "Bạn hãy giải thích nguyên nhân gây data leakage khi tiền xử lý.",
        "asked_at": _BASE_TIME,
    }
    payload.update(overrides)
    return payload


def test_public_constants_and_topic_aliases() -> None:
    """Các hằng giai đoạn, ngưỡng probe, pattern ID và alias Topic/PlanTopic khớp Q1-A."""
    assert MAX_PROBES_PER_MAIN_QUESTION == 2
    assert frozenset({"intro_project", "skills", "scenario"}) == SEEDED_STAGES
    assert frozenset({"intro_project"}) == UNSCORED_STAGES
    assert get_args(Stage) == (
        "intro_project",
        "project_deep_dive",
        "skills",
        "technical",
        "jd_gap",
        "scenario",
    )
    assert "Other" not in get_args(Topic)
    assert "Other" in get_args(PlanTopic)
    assert set(get_args(Topic)).issubset(set(get_args(PlanTopic)))

    assert re.fullmatch(JD_REQUIREMENT_ID_PATTERN, "R12")
    assert not re.fullmatch(JD_REQUIREMENT_ID_PATTERN, "r12")
    assert re.fullmatch(TOPIC_ID_PATTERN, "T10")
    assert not re.fullmatch(TOPIC_ID_PATTERN, "t10")
    assert re.fullmatch(TURN_ID_PATTERN, "turn_01-a")
    assert not re.fullmatch(TURN_ID_PATTERN, "turn 01")


def test_candidate_input_valid_defaults_and_boundaries() -> None:
    """CandidateInput áp dụng giá trị mặc định đúng và chấp nhận đúng các biên hợp lệ."""
    minimal = CandidateInput.model_validate(_valid_candidate_input_payload())
    assert minimal.technical_language == "vi"
    assert minimal.skills == []
    assert len(minimal.cv_projects) == 1

    # 19 mục dài 50 + 1 mục dài 12 + 19 dấu ", " (38 ký tự) = đúng 1000 ký tự
    skills_1000 = [f"s{idx:02d}_" + ("x" * 46) for idx in range(19)] + ["k" * 12]
    assert len(", ".join(skills_1000)) == 1000

    at_min = CandidateInput.model_validate(
        {
            "jd_text": "a" * 50,
            "skills": ["  PyTorch  "],
            "cv_projects": ["p" * 1000 for _ in range(5)],
            "technical_language": "en",
        }
    )
    assert at_min.skills == ["PyTorch"]
    assert at_min.technical_language == "en"
    assert len(at_min.cv_projects) == 5

    at_max = CandidateInput.model_validate(
        {
            "jd_text": "a" * 10000,
            "cv_projects": ["p"],
            "skills": skills_1000,
        }
    )
    assert len(at_max.jd_text) == 10000
    assert at_max.cv_projects == ["p"]


@pytest.mark.parametrize(
    "overrides",
    [
        {"jd_text": "a" * 49},
        {"jd_text": "a" * 10001},
        {"project_pitch": "b" * 50},
    ],
)
def test_candidate_input_rejects_out_of_bounds_jd_and_legacy_pitch(
    overrides: dict[str, object],
) -> None:
    """CandidateInput từ chối jd_text ngoài biên 50..10000 và từ chối trường cũ project_pitch."""
    with pytest.raises(ValidationError):
        CandidateInput.model_validate(_valid_candidate_input_payload(**overrides))


@pytest.mark.parametrize(
    "overrides",
    [
        # 19 mục 50 + 1 mục 13 + 38 ký tự ngăn cách = 1001 > 1000
        {"skills": [f"s{idx:02d}_" + ("x" * 46) for idx in range(19)] + ["k" * 13]},
        {"skills": [f"skill_{i}" for i in range(31)]},
        {"skills": [""]},
        {"skills": ["   "]},
        {"skills": ["a" * 61]},
        {"cv_projects": []},
        {"cv_projects": [""]},
        {"cv_projects": ["proj"] * 6},
        {"cv_projects": ["p" * 1001]},
        {"technical_language": "fr"},
        {"email": "hidden@example.invalid"},
    ],
)
def test_candidate_input_rejects_invalid_skills_cv_projects_language_and_extra_fields(
    overrides: dict[str, object],
) -> None:
    """CandidateInput chặn skills/cv_projects vượt giới hạn, ngôn ngữ sai và trường lạ."""
    with pytest.raises(ValidationError):
        CandidateInput.model_validate(_valid_candidate_input_payload(**overrides))


def test_jd_requirement_valid_other_topic_and_frozen() -> None:
    """JdRequirement chấp nhận topic 'Other', mặc định evidenced_in_profile=False và bất biến."""
    req = JdRequirement.model_validate(_valid_jd_requirement_payload("R1", topic="Other"))

    assert req.id == "R1"
    assert req.topic == "Other"
    assert req.evidenced_in_profile is False
    with pytest.raises(ValidationError):
        req.summary = "Thay đổi nội dung không được phép."  # type: ignore[misc]

    with pytest.raises(ValidationError):
        JdRequirement.model_validate(_valid_jd_requirement_payload("R1", extra_note="x"))


@pytest.mark.parametrize(
    "overrides",
    [
        {"id": "r1"},
        {"id": "J1"},
        {"id": "R"},
        {"id": "R1a"},
        {"id": ""},
        {"summary": "ngắn"},
        {"summary": "s" * 201},
        {"evidence": ""},
        {"evidence": "e" * 501},
    ],
)
def test_jd_requirement_rejects_invalid_id_and_bounds(overrides: dict[str, object]) -> None:
    """JdRequirement báo lỗi khi id sai định dạng R<số> hoặc summary/evidence ngoài biên."""
    with pytest.raises(ValidationError):
        JdRequirement.model_validate(_valid_jd_requirement_payload(**overrides))


def test_stage_goal_valid_frozen_and_bounds() -> None:
    """StageGoal hợp lệ với seed tùy chọn, bất biến và kiểm tra biên objective/seed."""
    goal = StageGoal(
        stage="technical",
        objective="Kiểm tra kiến thức cốt lõi theo yêu cầu tuyển dụng.",
        seed_question=None,
    )
    assert goal.seed_question is None
    with pytest.raises(ValidationError):
        goal.objective = "Cố sửa mục tiêu."  # type: ignore[misc]

    for bad in (
        {"objective": "ít"},
        {"objective": "o" * 301},
        {"seed_question": "Quá ngắn."},
        {"seed_question": "q" * 501},
        {"extra": "x"},
    ):
        with pytest.raises(ValidationError):
            StageGoal.model_validate(
                {
                    "stage": "skills",
                    "objective": "Mục tiêu hợp lệ đủ độ dài.",
                    "seed_question": "Câu hỏi seed hợp lệ đủ dài.",
                    **bad,
                }
            )


def test_stage_plan_valid_and_goal_for_returns_matching_goal() -> None:
    """StagePlan hợp lệ khi đủ 6 giai đoạn và goal_for trả đúng mục tiêu của giai đoạn."""
    plan = StagePlan.model_validate(_valid_stage_plan_payload())

    for stage_name in get_args(Stage):
        goal = plan.goal_for(stage_name)
        assert goal.stage == stage_name


def test_stage_plan_rejects_missing_or_duplicate_stage() -> None:
    """StagePlan báo lỗi khi thiếu giai đoạn hoặc có giai đoạn lặp lại."""
    with pytest.raises(ValidationError):
        StagePlan.model_validate(
            _valid_stage_plan_payload(goals=_valid_stage_goals(omit_stage="jd_gap"))
        )

    # Lặp lại khi vẫn đủ 6 phần tử (bỏ 1 stage, lặp 1 stage khác)
    goals_replace_with_dup = _valid_stage_goals(omit_stage="jd_gap", duplicate_stage="technical")
    with pytest.raises(ValidationError):
        StagePlan.model_validate(_valid_stage_plan_payload(goals=goals_replace_with_dup))

    # Đủ cả 6 stage nhưng lặp thêm 1 stage (7 phần tử)
    goals_extra_dup = _valid_stage_goals(duplicate_stage="technical")
    with pytest.raises(ValidationError):
        StagePlan.model_validate(_valid_stage_plan_payload(goals=goals_extra_dup))


@pytest.mark.parametrize("seeded_stage", ["intro_project", "skills", "scenario"])
def test_stage_plan_rejects_missing_seed_on_seeded_stages(seeded_stage: str) -> None:
    """StagePlan bắt buộc seed_question khác None ở intro_project, skills và scenario."""
    goals = _valid_stage_goals(unseeded_stage=seeded_stage)
    with pytest.raises(ValidationError):
        StagePlan.model_validate(_valid_stage_plan_payload(goals=goals))


@pytest.mark.parametrize(
    "overrides",
    [
        {"projects": []},
        {"projects": ["Dự án giả lập hợp lệ"] * 6},
        {"projects": ["ab"]},
        {"skills": [f"skill_{i}" for i in range(31)]},
    ],
)
def test_stage_plan_rejects_invalid_projects_and_skills_limits(
    overrides: dict[str, object],
) -> None:
    """StagePlan từ chối danh sách projects hoặc skills vượt giới hạn số lượng/độ dài."""
    with pytest.raises(ValidationError):
        StagePlan.model_validate(_valid_stage_plan_payload(**overrides))


def test_topic_public_valid_frozen_and_validation_rules() -> None:
    """TopicPublic mặc định difficulty_tier=None, bất biến và kiểm tra id/hint."""
    topic = TopicPublic.model_validate(_valid_topic_public_payload(difficulty_tier=None))
    assert topic.difficulty_tier is None
    with pytest.raises(ValidationError):
        topic.name = "Đổi tên chủ đề."  # type: ignore[misc]

    for bad in (
        {"topic_id": "t1"},
        {"topic_id": "X1"},
        {"jd_requirement_ids": ["R1", "R1"]},
        {"jd_requirement_ids": ["r1"]},
        {"probe_hints": ["Hint đủ dài"] * 6},
        {"probe_hints": ["ngắn"]},
        {"probe_hints": ["h" * 201]},
        {"must_have_keys": []},
    ):
        with pytest.raises(ValidationError):
            TopicPublic.model_validate(_valid_topic_public_payload(**bad))


def test_public_interview_plan_valid_and_uncovered_jd_requirement_ids() -> None:
    """PublicInterviewPlan hợp lệ khi còn JD chưa phủ và uncovered_jd_requirement_ids trả đúng."""
    full_plan = PublicInterviewPlan.model_validate(_valid_public_plan_payload())
    assert full_plan.uncovered_jd_requirement_ids() == []

    partial_plan = PublicInterviewPlan.model_validate(
        _valid_public_plan_payload(
            topics=[_valid_topic_public_payload("T1", jd_requirement_ids=["R1"])]
        )
    )
    assert partial_plan.uncovered_jd_requirement_ids() == ["R2"]


@pytest.mark.parametrize(
    "overrides",
    [
        {
            "jd_requirements": [
                _valid_jd_requirement_payload("R1"),
                _valid_jd_requirement_payload("R1", summary="Yêu cầu thứ hai trùng mã."),
            ]
        },
        {
            "topics": [
                _valid_topic_public_payload("T1", jd_requirement_ids=["R1"]),
                _valid_topic_public_payload(
                    "T1", name="Chủ đề trùng mã", jd_requirement_ids=["R2"]
                ),
            ]
        },
        {
            "topics": [
                _valid_topic_public_payload("T1", jd_requirement_ids=["R9"]),
            ]
        },
        {"jd_requirements": []},
        {"topics": []},
        {"glossary": [f"term_{i}" for i in range(51)]},
        {"glossary": [""]},
        {"glossary": ["t" * 61]},
    ],
)
def test_public_interview_plan_rejects_duplicates_missing_refs_and_empty_lists(
    overrides: dict[str, object],
) -> None:
    """PublicInterviewPlan từ chối trùng id, R không tồn tại, list rỗng và glossary lỗi."""
    with pytest.raises(ValidationError):
        PublicInterviewPlan.model_validate(_valid_public_plan_payload(**overrides))


def test_term_correction_valid_frozen_and_bounds() -> None:
    """TermCorrection hợp lệ, bất biến và từ chối chuỗi rỗng/vượt 60 ký tự hoặc trường lạ."""
    corr = TermCorrection(original="lo ra", corrected="LoRA")
    assert corr.original == "lo ra"
    assert corr.corrected == "LoRA"
    with pytest.raises(ValidationError):
        corr.corrected = "QLoRA"  # type: ignore[misc]

    for bad in (
        {"original": "", "corrected": "LoRA"},
        {"original": "a" * 61, "corrected": "LoRA"},
        {"original": "lo ra", "corrected": ""},
        {"original": "lo ra", "corrected": "b" * 61},
        {"original": "lo ra", "corrected": "LoRA", "extra": 1},
    ):
        with pytest.raises(ValidationError):
            TermCorrection.model_validate(bad)


def test_interview_turn_valid_main_and_probe_with_answer() -> None:
    """InterviewTurn hợp lệ cho cả lượt main chưa trả lời và lượt probe có đầy đủ dữ liệu."""
    unanswered_main = InterviewTurn.model_validate(_valid_turn_payload())
    assert unanswered_main.answer_raw is None
    assert unanswered_main.term_corrections == []

    answered_same_time = InterviewTurn.model_validate(
        _valid_turn_payload(
            turn_id="turn_2",
            kind="probe",
            probe_type="counter_example",
            answer_raw="x" * 4000,
            answer_cleaned="y" * 4000,
            term_corrections=[TermCorrection(original="lo ra", corrected="LoRA")],
            jd_requirement_ids_answered=["R1"],
            answered_at=_BASE_TIME,
        )
    )
    assert len(answered_same_time.answer_raw or "") == 4000

    answered_later = InterviewTurn.model_validate(
        _valid_turn_payload(
            turn_id="turn_3",
            answer_raw="Ứng viên trả lời về cách fit scaler chỉ trên tập train.",
            answered_at=_BASE_TIME + timedelta(seconds=30),
        )
    )
    assert answered_later.answered_at is not None


@pytest.mark.parametrize(
    "overrides",
    [
        {"kind": "probe", "probe_type": None},
        {"kind": "main", "probe_type": "ablation_probe"},
        {"answer_raw": None, "answered_at": _BASE_TIME + timedelta(seconds=5)},
        {
            "answer_raw": "Đã trả lời",
            "answered_at": _BASE_TIME - timedelta(seconds=1),
        },
        {"answer_raw": None, "jd_requirement_ids_answered": ["R1"]},
        {"answer_raw": None, "answer_cleaned": "Bản dọn không hợp lệ khi chưa có bản thô."},
        {
            "answer_raw": None,
            "term_corrections": [{"original": "lo ra", "corrected": "LoRA"}],
        },
        {"answer_raw": "a" * 4001},
        {"main_question_index": 0},
        {"topic_id": "bad"},
        {"answer_raw": "Có trả lời", "jd_requirement_ids_answered": ["X1"]},
    ],
)
def test_interview_turn_rejects_invalid_probe_answer_and_timestamp_combinations(
    overrides: dict[str, object],
) -> None:
    """InterviewTurn từ chối tổ hợp probe/main, answered_at, jd_requirement_ids và độ dài sai."""
    with pytest.raises(ValidationError):
        InterviewTurn.model_validate(_valid_turn_payload(**overrides))


def test_transcript_valid_with_two_probes_per_main_question() -> None:
    """Transcript chấp nhận tối đa 2 probe cho mỗi main_question_index và cho phép turns rỗng."""
    empty_transcript = Transcript.model_validate(
        {"session_id": "sess_01", "technical_language": "vi", "turns": []}
    )
    assert empty_transcript.turns == []

    turns = [
        _valid_turn_payload("t1", kind="main", main_question_index=1),
        _valid_turn_payload(
            "t2",
            kind="probe",
            probe_type="fundamental_drill_down",
            main_question_index=1,
        ),
        _valid_turn_payload(
            "t3",
            kind="probe",
            probe_type="constraint_change",
            main_question_index=1,
        ),
        _valid_turn_payload("t4", kind="main", main_question_index=2),
    ]
    transcript = Transcript.model_validate(
        {"session_id": "sess_01", "technical_language": "vi", "turns": turns}
    )
    assert len(transcript.turns) == 4


@pytest.mark.parametrize(
    ("session_id", "turns"),
    [
        (
            "sess_dup",
            [
                _valid_turn_payload("t1", kind="main", main_question_index=1),
                _valid_turn_payload("t1", kind="main", main_question_index=2),
            ],
        ),
        (
            "sess_3_probes",
            [
                _valid_turn_payload("t1", kind="main", main_question_index=1),
                _valid_turn_payload(
                    "t2",
                    kind="probe",
                    probe_type="fundamental_drill_down",
                    main_question_index=1,
                ),
                _valid_turn_payload(
                    "t3",
                    kind="probe",
                    probe_type="counter_example",
                    main_question_index=1,
                ),
                _valid_turn_payload(
                    "t4",
                    kind="probe",
                    probe_type="ablation_probe",
                    main_question_index=1,
                ),
            ],
        ),
        (
            "sess_probe_first_1",
            [
                _valid_turn_payload(
                    "t1",
                    kind="probe",
                    probe_type="fundamental_drill_down",
                    main_question_index=1,
                ),
            ],
        ),
        (
            "sess_probe_first_2",
            [
                _valid_turn_payload("t1", kind="main", main_question_index=1),
                _valid_turn_payload(
                    "t2",
                    kind="probe",
                    probe_type="practical_scenario_check",
                    main_question_index=2,
                ),
            ],
        ),
        (
            "sess_decreasing_idx",
            [
                _valid_turn_payload("t1", kind="main", main_question_index=2),
                _valid_turn_payload("t2", kind="main", main_question_index=1),
            ],
        ),
        ("sess bad", []),
        ("", []),
        ("s" * 65, []),
    ],
)
def test_transcript_rejects_duplicate_turn_ids_probe_overflow_and_bad_ordering(
    session_id: str,
    turns: list[dict[str, object]],
) -> None:
    """Transcript chặn turn_id trùng, >2 probe/câu, probe đầu chỉ số, giảm chỉ số, sai session."""
    with pytest.raises(ValidationError):
        Transcript.model_validate(
            {"session_id": session_id, "technical_language": "vi", "turns": turns}
        )


def test_topic_progress_and_jd_coverage_entry_behavior() -> None:
    """TopicProgress mặc định 'unclear'; JdCoverageEntry.covered phụ thuộc danh sách lượt."""
    tp = TopicProgress(topic_id="T1")
    assert tp.status == "unclear"

    entry_empty = JdCoverageEntry(jd_requirement_id="R1")
    assert entry_empty.covered is False

    entry_covered = JdCoverageEntry(jd_requirement_id="R1", answered_turn_ids=["turn_1"])
    assert entry_covered.covered is True

    with pytest.raises(ValidationError):
        TopicProgress(topic_id="bad")
    with pytest.raises(ValidationError):
        TopicProgress(topic_id="T1", status="unknown")  # type: ignore[arg-type]
    with pytest.raises(ValidationError):
        JdCoverageEntry(jd_requirement_id="bad")


def test_isolated_session_state_from_plan_and_json_round_trip() -> None:
    """from_plan khởi tạo state đúng quy ước và round-trip JSON bảo toàn toàn bộ giá trị."""
    plan = PublicInterviewPlan.model_validate(_valid_public_plan_payload())
    state = IsolatedInterviewSessionState.from_plan("sess_01", plan)

    assert state.session_id == "sess_01"
    assert state.technical_language == "vi"
    assert state.current_stage == "intro_project"
    assert state.main_questions_asked == 0
    assert state.probes_on_current_main == 0
    assert state.started_at is None
    assert state.turns == []
    assert [item.topic_id for item in state.topic_progress] == ["T1", "T2"]
    assert all(item.status == "unclear" for item in state.topic_progress)
    assert [item.jd_requirement_id for item in state.jd_coverage] == ["R1", "R2"]
    assert all(not item.covered for item in state.jd_coverage)

    populated = IsolatedInterviewSessionState.model_validate(
        {
            "session_id": "sess_01",
            "technical_language": "vi",
            "current_stage": "technical",
            "started_at": _BASE_TIME,
            "turns": [
                _valid_turn_payload(
                    "turn_1",
                    answer_raw="Em fit StandardScaler trên tập train rồi mới transform tập test.",
                    jd_requirement_ids_answered=["R1"],
                    answered_at=_BASE_TIME + timedelta(seconds=20),
                )
            ],
            "topic_progress": [
                {"topic_id": "T1", "status": "solid"},
                {"topic_id": "T2", "status": "unclear"},
            ],
            "jd_coverage": [
                {"jd_requirement_id": "R1", "answered_turn_ids": ["turn_1"]},
                {"jd_requirement_id": "R2", "answered_turn_ids": []},
            ],
        }
    )
    assert populated.main_questions_asked == 1
    assert populated.probes_on_current_main == 0
    dumped_json = populated.model_dump_json()
    assert "main_questions_asked" not in dumped_json
    assert "probes_on_current_main" not in dumped_json
    restored = IsolatedInterviewSessionState.model_validate_json(dumped_json)
    assert restored == populated


@pytest.mark.parametrize(
    "overrides",
    [
        {
            "topic_progress": [
                {"topic_id": "T1", "status": "unclear"},
                {"topic_id": "T1", "status": "solid"},
            ]
        },
        {
            "jd_coverage": [
                {"jd_requirement_id": "R1", "answered_turn_ids": []},
                {"jd_requirement_id": "R1", "answered_turn_ids": []},
            ]
        },
        {
            "turns": [],
            "jd_coverage": [
                {"jd_requirement_id": "R1", "answered_turn_ids": ["missing_turn"]},
            ],
        },
    ],
)
def test_isolated_session_state_rejects_invalid_probes_duplicates_and_dangling_turn_refs(
    overrides: dict[str, object],
) -> None:
    """IsolatedInterviewSessionState chặn trùng id và answered_turn_ids không tồn tại."""
    payload: dict[str, object] = {
        "session_id": "sess_01",
        "technical_language": "vi",
        "current_stage": "intro_project",
    }
    payload.update(overrides)
    with pytest.raises(ValidationError):
        IsolatedInterviewSessionState.model_validate(payload)


def test_transcript_valid_consecutive_main_indices_with_mixed_probes() -> None:
    """Transcript hợp lệ khi câu chính bắt đầu từ 1, tăng đều 1 và mỗi nhóm chỉ có 1 main đầu."""
    turns = [
        _valid_turn_payload("t1", kind="main", main_question_index=1),
        _valid_turn_payload(
            "t2",
            kind="probe",
            probe_type="fundamental_drill_down",
            main_question_index=1,
        ),
        _valid_turn_payload(
            "t3",
            kind="probe",
            probe_type="counter_example",
            main_question_index=1,
        ),
        _valid_turn_payload("t4", kind="main", main_question_index=2),
        _valid_turn_payload("t5", kind="main", main_question_index=3),
        _valid_turn_payload(
            "t6",
            kind="probe",
            probe_type="practical_scenario_check",
            main_question_index=3,
        ),
    ]
    transcript = Transcript.model_validate(
        {"session_id": "sess_v1_ok", "technical_language": "vi", "turns": turns}
    )

    assert len(transcript.turns) == 6
    assert [turn.main_question_index for turn in transcript.turns] == [1, 1, 1, 2, 3, 3]


@pytest.mark.parametrize(
    "turns",
    [
        [
            _valid_turn_payload("t1", kind="main", main_question_index=1),
            _valid_turn_payload("t2", kind="main", main_question_index=1),
        ],
        [
            _valid_turn_payload("t1", kind="main", main_question_index=1),
            _valid_turn_payload("t2", kind="main", main_question_index=1),
            _valid_turn_payload(
                "t3",
                kind="probe",
                probe_type="fundamental_drill_down",
                main_question_index=1,
            ),
            _valid_turn_payload(
                "t4",
                kind="probe",
                probe_type="counter_example",
                main_question_index=1,
            ),
        ],
        [
            _valid_turn_payload(
                "t1",
                kind="probe",
                probe_type="fundamental_drill_down",
                main_question_index=1,
            ),
            _valid_turn_payload("t2", kind="main", main_question_index=1),
        ],
        [
            _valid_turn_payload("t1", kind="main", main_question_index=1),
            _valid_turn_payload(
                "t2",
                kind="probe",
                probe_type="counter_example",
                main_question_index=1,
            ),
            _valid_turn_payload("t3", kind="main", main_question_index=1),
        ],
        [
            _valid_turn_payload("t1", kind="main", main_question_index=1),
            _valid_turn_payload(
                "t2",
                kind="probe",
                probe_type="ablation_probe",
                main_question_index=2,
            ),
            _valid_turn_payload("t3", kind="main", main_question_index=2),
        ],
        [
            _valid_turn_payload("t1", kind="main", main_question_index=2),
        ],
        [
            _valid_turn_payload("t1", kind="main", main_question_index=3),
        ],
        [
            _valid_turn_payload("t1", kind="main", main_question_index=1),
            _valid_turn_payload("t2", kind="main", main_question_index=5),
        ],
        [
            _valid_turn_payload("t1", kind="main", main_question_index=1),
            _valid_turn_payload(
                "t2",
                kind="probe",
                probe_type="constraint_change",
                main_question_index=1,
            ),
            _valid_turn_payload("t3", kind="main", main_question_index=3),
        ],
        [
            _valid_turn_payload("t1", kind="main", main_question_index=1),
            _valid_turn_payload("t2", kind="main", main_question_index=2),
            _valid_turn_payload(
                "t3",
                kind="probe",
                probe_type="practical_scenario_check",
                main_question_index=1,
            ),
        ],
    ],
    ids=[
        "duplicate_main_same_index",
        "duplicate_main_with_probes",
        "probe_before_main_in_first_group",
        "main_after_probe_in_same_group",
        "probe_before_main_in_second_group",
        "start_index_two",
        "start_index_three",
        "skipped_index_1_to_5",
        "skipped_index_after_probe",
        "probe_referencing_previous_main",
    ],
)
def test_transcript_rejects_v1_invalid_main_grouping_and_index_progression(
    turns: list[dict[str, object]],
) -> None:
    """V1: Transcript chặn trùng main, main không đứng đầu nhóm, bắt đầu != 1 và nhảy cóc."""
    with pytest.raises(ValidationError):
        Transcript.model_validate(
            {"session_id": "sess_v1", "technical_language": "vi", "turns": turns}
        )


def test_isolated_session_state_valid_turns_sequence_and_jd_coverage() -> None:
    """IsolatedInterviewSessionState hợp lệ với chuỗi lượt chuẩn và tham chiếu phủ JD thật."""
    state = IsolatedInterviewSessionState.model_validate(
        {
            "session_id": "sess_v2_v3_ok",
            "technical_language": "vi",
            "current_stage": "technical",
            "started_at": _BASE_TIME,
            "turns": [
                _valid_turn_payload(
                    "t1",
                    kind="main",
                    main_question_index=1,
                    answer_raw="Em fit scaler chỉ trên tập train để tránh data leakage.",
                    jd_requirement_ids_answered=["R1"],
                    answered_at=_BASE_TIME + timedelta(seconds=15),
                ),
                _valid_turn_payload(
                    "t2",
                    kind="probe",
                    probe_type="counter_example",
                    main_question_index=1,
                    answer_raw="Trong cross-validation em đặt scaler bên trong Pipeline.",
                    jd_requirement_ids_answered=["R1", "R2"],
                    answered_at=_BASE_TIME + timedelta(seconds=35),
                ),
                _valid_turn_payload(
                    "t3",
                    kind="probe",
                    probe_type="constraint_change",
                    main_question_index=1,
                    answer_raw="Với dữ liệu chuỗi thời gian em dùng TimeSeriesSplit.",
                    jd_requirement_ids_answered=[],
                    answered_at=_BASE_TIME + timedelta(seconds=55),
                ),
                _valid_turn_payload(
                    "t4",
                    kind="main",
                    main_question_index=2,
                    answer_raw=None,
                ),
            ],
            "topic_progress": [
                {"topic_id": "T1", "status": "solid"},
                {"topic_id": "T2", "status": "unclear"},
            ],
            "jd_coverage": [
                {"jd_requirement_id": "R1", "answered_turn_ids": ["t1", "t2"]},
                {"jd_requirement_id": "R2", "answered_turn_ids": ["t2"]},
                {"jd_requirement_id": "R3", "answered_turn_ids": []},
            ],
        }
    )

    assert len(state.turns) == 4
    assert state.main_questions_asked == 2
    assert state.probes_on_current_main == 0
    assert [entry.covered for entry in state.jd_coverage] == [True, True, False]


@pytest.mark.parametrize(
    "turns",
    [
        [
            _valid_turn_payload("t1", kind="main", main_question_index=1),
            _valid_turn_payload("t1", kind="main", main_question_index=2),
        ],
        [
            _valid_turn_payload("t1", kind="main", main_question_index=1),
            _valid_turn_payload(
                "t2",
                kind="probe",
                probe_type="fundamental_drill_down",
                main_question_index=1,
            ),
            _valid_turn_payload(
                "t3",
                kind="probe",
                probe_type="counter_example",
                main_question_index=1,
            ),
            _valid_turn_payload(
                "t4",
                kind="probe",
                probe_type="ablation_probe",
                main_question_index=1,
            ),
        ],
        [
            _valid_turn_payload("t1", kind="main", main_question_index=1),
            _valid_turn_payload("t2", kind="main", main_question_index=1),
        ],
        [
            _valid_turn_payload(
                "t1",
                kind="probe",
                probe_type="fundamental_drill_down",
                main_question_index=1,
            ),
            _valid_turn_payload("t2", kind="main", main_question_index=1),
        ],
        [
            _valid_turn_payload("t1", kind="main", main_question_index=3),
        ],
        [
            _valid_turn_payload("t1", kind="main", main_question_index=1),
            _valid_turn_payload("t2", kind="main", main_question_index=5),
        ],
        [
            _valid_turn_payload("t1", kind="main", main_question_index=2),
            _valid_turn_payload("t2", kind="main", main_question_index=1),
        ],
    ],
    ids=[
        "duplicate_turn_id",
        "three_probes_for_one_main",
        "duplicate_main_same_index",
        "main_not_first_in_group",
        "start_index_not_one",
        "skipped_main_index",
        "decreasing_main_index",
    ],
)
def test_isolated_session_state_rejects_v3_invalid_turn_sequence(
    turns: list[dict[str, object]],
) -> None:
    """V3: IsolatedInterviewSessionState áp kiểm chuỗi lượt (turn_id trùng, >2 probe, V1)."""
    with pytest.raises(ValidationError):
        IsolatedInterviewSessionState.model_validate(
            {
                "session_id": "sess_v3",
                "technical_language": "vi",
                "current_stage": "technical",
                "turns": turns,
            }
        )


@pytest.mark.parametrize("blank_answer", ["", " ", "   \t\n  "])
def test_interview_turn_rejects_empty_or_whitespace_answer_when_covering_jd(
    blank_answer: str,
) -> None:
    """V2: InterviewTurn không cho phép đánh dấu phủ yêu cầu JD khi answer_raw rỗng."""
    with pytest.raises(ValidationError):
        InterviewTurn.model_validate(
            _valid_turn_payload(
                "t1",
                answer_raw=blank_answer,
                jd_requirement_ids_answered=["R1"],
            )
        )


@pytest.mark.parametrize(
    ("turns", "jd_coverage"),
    [
        (
            [
                _valid_turn_payload(
                    "t1",
                    kind="main",
                    main_question_index=1,
                    answer_raw=None,
                )
            ],
            [{"jd_requirement_id": "R1", "answered_turn_ids": ["t1"]}],
        ),
        (
            [
                _valid_turn_payload(
                    "t1",
                    kind="main",
                    main_question_index=1,
                    answer_raw="",
                    jd_requirement_ids_answered=[],
                )
            ],
            [{"jd_requirement_id": "R1", "answered_turn_ids": ["t1"]}],
        ),
        (
            [
                _valid_turn_payload(
                    "t1",
                    kind="main",
                    main_question_index=1,
                    answer_raw="   \t\n  ",
                    jd_requirement_ids_answered=[],
                )
            ],
            [{"jd_requirement_id": "R1", "answered_turn_ids": ["t1"]}],
        ),
        (
            [
                _valid_turn_payload(
                    "t1",
                    kind="main",
                    main_question_index=1,
                    answer_raw="Em trình bày tổng quan mô hình.",
                    jd_requirement_ids_answered=[],
                )
            ],
            [{"jd_requirement_id": "R1", "answered_turn_ids": ["t1"]}],
        ),
        (
            [
                _valid_turn_payload(
                    "t1",
                    kind="main",
                    main_question_index=1,
                    answer_raw="Em trình bày kiến trúc RAG.",
                    jd_requirement_ids_answered=["R2"],
                )
            ],
            [{"jd_requirement_id": "R1", "answered_turn_ids": ["t1"]}],
        ),
        (
            [
                _valid_turn_payload(
                    "t1",
                    kind="main",
                    main_question_index=1,
                    answer_raw="Em tách train/test trước khi fit scaler.",
                    jd_requirement_ids_answered=["R1"],
                    answered_at=_BASE_TIME + timedelta(seconds=15),
                ),
                _valid_turn_payload(
                    "t2",
                    kind="main",
                    main_question_index=2,
                    answer_raw=None,
                ),
            ],
            [{"jd_requirement_id": "R1", "answered_turn_ids": ["t1", "t2"]}],
        ),
    ],
    ids=[
        "unanswered_turn",
        "empty_answer_turn",
        "whitespace_only_answer_turn",
        "answered_turn_without_jd_ids",
        "answered_turn_with_different_jd_id",
        "mixed_valid_and_unanswered_refs",
    ],
)
def test_isolated_session_state_rejects_v2_invalid_jd_coverage_references(
    turns: list[dict[str, object]],
    jd_coverage: list[dict[str, object]],
) -> None:
    """V2: jd_coverage trỏ tới lượt chưa trả lời, rỗng hoặc thiếu jd_requirement_id phải lỗi."""
    with pytest.raises(ValidationError):
        IsolatedInterviewSessionState.model_validate(
            {
                "session_id": "sess_v2",
                "technical_language": "vi",
                "current_stage": "technical",
                "turns": turns,
                "jd_coverage": jd_coverage,
            }
        )


def test_isolated_session_state_r1_counters_derived_from_turns_and_excluded_from_schema() -> None:
    """R1: bộ đếm suy ra từ turns qua property và không nằm trong model_fields hay JSON."""
    assert "main_questions_asked" not in IsolatedInterviewSessionState.model_fields
    assert "probes_on_current_main" not in IsolatedInterviewSessionState.model_fields

    empty_state = IsolatedInterviewSessionState.model_validate(
        {
            "session_id": "sess_r1_empty",
            "technical_language": "vi",
            "current_stage": "intro_project",
            "turns": [],
        }
    )
    assert empty_state.main_questions_asked == 0
    assert empty_state.probes_on_current_main == 0
    empty_json = empty_state.model_dump_json()
    assert "main_questions_asked" not in empty_json
    assert "probes_on_current_main" not in empty_json

    state_two_mains = IsolatedInterviewSessionState.model_validate(
        {
            "session_id": "sess_r1_two",
            "technical_language": "vi",
            "current_stage": "technical",
            "turns": [
                _valid_turn_payload("t1", kind="main", main_question_index=1),
                _valid_turn_payload(
                    "t2",
                    kind="probe",
                    probe_type="fundamental_drill_down",
                    main_question_index=1,
                ),
                _valid_turn_payload("t3", kind="main", main_question_index=2),
            ],
        }
    )
    assert state_two_mains.main_questions_asked == 2
    assert state_two_mains.probes_on_current_main == 0

    state_two_probes = IsolatedInterviewSessionState.model_validate(
        {
            "session_id": "sess_r1_probes",
            "technical_language": "vi",
            "current_stage": "technical",
            "turns": [
                _valid_turn_payload("t1", kind="main", main_question_index=1),
                _valid_turn_payload(
                    "t2",
                    kind="probe",
                    probe_type="fundamental_drill_down",
                    main_question_index=1,
                ),
                _valid_turn_payload(
                    "t3",
                    kind="probe",
                    probe_type="counter_example",
                    main_question_index=1,
                ),
            ],
        }
    )
    assert state_two_probes.main_questions_asked == 1
    assert state_two_probes.probes_on_current_main == 2


@pytest.mark.parametrize(
    "extra_counters",
    [
        {"main_questions_asked": 0},
        {"probes_on_current_main": 0},
        {"main_questions_asked": 1, "probes_on_current_main": 1},
    ],
)
def test_isolated_session_state_r1_forbids_counter_fields_in_payload(
    extra_counters: dict[str, object],
) -> None:
    """R1: payload còn chứa main_questions_asked hoặc probes_on_current_main bị từ chối."""
    payload: dict[str, object] = {
        "session_id": "sess_r1_forbid",
        "technical_language": "vi",
        "current_stage": "intro_project",
    }
    payload.update(extra_counters)
    with pytest.raises(ValidationError):
        IsolatedInterviewSessionState.model_validate(payload)


def test_jd_coverage_entry_r2_rejects_duplicate_answered_turn_ids() -> None:
    """R2: JdCoverageEntry chặn trùng mã lượt trong answered_turn_ids."""
    valid = JdCoverageEntry(jd_requirement_id="R1", answered_turn_ids=["t1", "t2"])
    assert valid.answered_turn_ids == ["t1", "t2"]

    with pytest.raises(ValidationError):
        JdCoverageEntry(jd_requirement_id="R1", answered_turn_ids=["t1", "t1"])


@pytest.mark.parametrize(
    ("stage", "topic_id"),
    [
        ("technical", "T1"),
        ("project_deep_dive", None),
    ],
)
def test_r3_probe_matching_stage_and_topic_valid_in_transcript_and_state(
    stage: Stage,
    topic_id: str | None,
) -> None:
    """R3: probe cùng stage và topic_id (kể cả None) với câu chính đều hợp lệ."""
    turns = [
        _valid_turn_payload(
            "t1", stage=stage, topic_id=topic_id, kind="main", main_question_index=1
        ),
        _valid_turn_payload(
            "t2",
            stage=stage,
            topic_id=topic_id,
            kind="probe",
            probe_type="fundamental_drill_down",
            main_question_index=1,
        ),
    ]
    transcript = Transcript.model_validate(
        {"session_id": "sess_r3_ok", "technical_language": "vi", "turns": turns}
    )
    state = IsolatedInterviewSessionState.model_validate(
        {
            "session_id": "sess_r3_ok",
            "technical_language": "vi",
            "current_stage": stage,
            "turns": turns,
        }
    )
    assert len(transcript.turns) == 2
    assert len(state.turns) == 2


@pytest.mark.parametrize(
    ("main_stage", "main_topic", "probe_stage", "probe_topic"),
    [
        ("technical", "T1", "skills", "T1"),
        ("technical", "T1", "technical", "T2"),
        ("technical", "T1", "technical", None),
        ("project_deep_dive", None, "project_deep_dive", "T1"),
    ],
    ids=[
        "probe_different_stage",
        "probe_different_topic",
        "probe_none_vs_topic",
        "probe_topic_vs_none",
    ],
)
def test_r3_probe_mismatched_stage_or_topic_rejected_in_transcript_and_state(
    main_stage: Stage,
    main_topic: str | None,
    probe_stage: Stage,
    probe_topic: str | None,
) -> None:
    """R3: Transcript và state đều chặn probe lệch stage hoặc topic_id với câu chính."""
    turns = [
        _valid_turn_payload(
            "t1",
            stage=main_stage,
            topic_id=main_topic,
            kind="main",
            main_question_index=1,
        ),
        _valid_turn_payload(
            "t2",
            stage=probe_stage,
            topic_id=probe_topic,
            kind="probe",
            probe_type="counter_example",
            main_question_index=1,
        ),
    ]
    with pytest.raises(ValidationError):
        Transcript.model_validate(
            {"session_id": "sess_r3_bad", "technical_language": "vi", "turns": turns}
        )
    with pytest.raises(ValidationError):
        IsolatedInterviewSessionState.model_validate(
            {
                "session_id": "sess_r3_bad",
                "technical_language": "vi",
                "current_stage": main_stage,
                "turns": turns,
            }
        )


def test_hr_language_defaults_to_en_for_legacy_json_and_round_trips() -> None:
    """JSON cũ thiếu hr_language mặc định là 'en'; giá trị mới bảo toàn khi round-trip."""
    legacy_candidate = CandidateInput.model_validate_json(
        json.dumps(_valid_candidate_input_payload())
    )
    assert legacy_candidate.hr_language == "en"

    legacy_plan = PublicInterviewPlan.model_validate_json(json.dumps(_valid_public_plan_payload()))
    assert legacy_plan.hr_language == "en"

    legacy_state = IsolatedInterviewSessionState.model_validate_json(
        json.dumps(
            {
                "session_id": "sess_legacy_state",
                "technical_language": "vi",
                "current_stage": "intro_project",
            }
        )
    )
    assert legacy_state.hr_language == "en"

    cand_vi = CandidateInput.model_validate(_valid_candidate_input_payload(hr_language="vi"))
    assert CandidateInput.model_validate_json(cand_vi.model_dump_json()).hr_language == "vi"

    plan_vi = PublicInterviewPlan.model_validate(_valid_public_plan_payload(hr_language="vi"))
    assert PublicInterviewPlan.model_validate_json(plan_vi.model_dump_json()).hr_language == "vi"

    state_vi = IsolatedInterviewSessionState.from_plan("sess_hr_vi", plan_vi)
    assert state_vi.hr_language == "vi"
    assert (
        IsolatedInterviewSessionState.model_validate_json(state_vi.model_dump_json()).hr_language
        == "vi"
    )
    assert IsolatedInterviewSessionState.from_plan("sess_hr_en", legacy_plan).hr_language == "en"


@pytest.mark.parametrize("bad_lang", ["fr", "", "VI", "english", 123])
def test_hr_language_rejects_invalid_values(bad_lang: object) -> None:
    """CandidateInput, PublicInterviewPlan và State từ chối hr_language ngoài 'vi'/'en'."""
    with pytest.raises(ValidationError):
        CandidateInput.model_validate(_valid_candidate_input_payload(hr_language=bad_lang))

    with pytest.raises(ValidationError):
        PublicInterviewPlan.model_validate(_valid_public_plan_payload(hr_language=bad_lang))

    with pytest.raises(ValidationError):
        IsolatedInterviewSessionState.model_validate(
            {
                "session_id": "sess_bad_hr",
                "technical_language": "vi",
                "hr_language": bad_lang,
                "current_stage": "intro_project",
            }
        )
