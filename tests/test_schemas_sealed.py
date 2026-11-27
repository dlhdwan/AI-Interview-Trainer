"""Unit tests cho các schema rubric niêm phong trong `src.schemas.sealed`."""

from datetime import UTC, datetime, timedelta

import pytest
from pydantic import ValidationError

from src.schemas.public import (
    REVIEWED_STATUS,
    CandidateInput,
    InterviewTurn,
    JdRequirement,
    PublicInterviewPlan,
    SourceRef,
    StageGoal,
    StagePlan,
    TopicPublic,
    Transcript,
)
from src.schemas.sealed import (
    AcademicPlannerEvaluatorState,
    ConceptQuestion,
    ConceptQuestionBank,
    DraftKey,
    DraftTrap,
    KeyVerdict,
    MustHaveKey,
    ProductThinkingRubric,
    RedFlag,
    RubricKey,
    RubricTrap,
    SealedRubric,
    TopicJudgement,
    TopicRubric,
    TopicRubricDraft,
    TopicScoreResult,
    TrapVerdict,
    TurnAssignment,
    check_evaluation_consistency,
    check_rubric_matches_plan,
)


def _valid_question_payload(**overrides: object) -> dict[str, object]:
    """Tạo dữ liệu hợp lệ tối thiểu cho một ConceptQuestion."""
    payload: dict[str, object] = {
        "id": "ml_data_leakage_01",
        "topic": "ML_Fundamentals",
        "difficulty_tier": "fundamental",
        "question": "Data leakage là gì và vì sao làm sai lệch đánh giá mô hình?",
        "must_have_keys": [
            {"key": "Thông tin từ tập kiểm thử rò rỉ vào quá trình huấn luyện.", "points": 4.0},
            {"key": "Làm điểm đánh giá offline cao giả tạo, kém tổng quát hóa.", "points": 3.0},
            {"key": "Khắc phục bằng cách fit bước tiền xử lý chỉ trên tập train.", "points": 3.0},
        ],
        "red_flags": [
            {
                "trap": "Chuẩn hóa toàn bộ dữ liệu trước khi chia train/test là đúng chuẩn.",
                "penalty": 2.5,
                "critical": True,
            }
        ],
        "review_status": "draft",
        "reviewed_by": None,
        "reviewed_at": None,
        "source": None,
    }
    payload.update(overrides)
    return payload


def test_concept_question_valid_draft_with_three_keys_and_critical_trap() -> None:
    """Câu hỏi hợp lệ (4 + 3 + 3 điểm, 1 trap critical, trạng thái draft) parse thành công."""
    item = ConceptQuestion.model_validate(_valid_question_payload())

    assert item.id == "ml_data_leakage_01"
    assert item.topic == "ML_Fundamentals"
    assert item.difficulty_tier == "fundamental"
    assert item.review_status == "draft"
    assert item.core_technical_truth is None
    assert len(item.must_have_keys) == 3
    assert item.red_flags[0].critical is True


def test_concept_question_accepts_five_plus_five_and_optional_truth() -> None:
    """Chấp nhận tổng điểm 5 + 5, source hợp lệ và trường tùy chọn core_technical_truth."""
    truth = "Data leakage xảy ra khi dữ liệu ngoài tập huấn luyện ảnh hưởng tới tham số mô hình."
    item = ConceptQuestion.model_validate(
        _valid_question_payload(
            must_have_keys=[
                {"key": "Ý cốt lõi thứ nhất đầy đủ nội dung.", "points": 5.0},
                {"key": "Ý cốt lõi thứ hai đầy đủ nội dung.", "points": 5.0},
            ],
            core_technical_truth=truth,
            source=SourceRef(
                file="Cam_Nang_Phong_Van_AI_ML_50_Cau_Hoi.pdf",
                page=2,
                question_label="Q4",
            ),
        )
    )

    assert item.core_technical_truth == truth
    assert item.source is not None
    assert item.source.question_label == "Q4"


def test_concept_question_rejects_out_of_bounds_core_technical_truth() -> None:
    """core_technical_truth phải nằm trong khoảng 10..800 ký tự nếu được cung cấp."""
    with pytest.raises(ValidationError):
        ConceptQuestion.model_validate(_valid_question_payload(core_technical_truth="quá ngắn"))

    with pytest.raises(ValidationError):
        ConceptQuestion.model_validate(_valid_question_payload(core_technical_truth="a" * 801))


@pytest.mark.parametrize(
    "points_list",
    [
        [4.0, 3.0, 2.5],  # Tổng 9.5 != 10
        [4.0, 3.5, 3.0],  # Tổng 10.5 != 10
        [3.3, 3.3, 3.4],  # Tổng 10.0 nhưng không phải bội số 0.5
    ],
)
def test_concept_question_rejects_invalid_key_points_sum_or_step(
    points_list: list[float],
) -> None:
    """Báo lỗi khi tổng điểm các key khác 10 hoặc điểm không phải bội số của 0.5."""
    keys = [{"key": f"Ý chính số {idx}", "points": pts} for idx, pts in enumerate(points_list, 1)]
    with pytest.raises(ValidationError):
        ConceptQuestion.model_validate(_valid_question_payload(must_have_keys=keys))


def test_concept_question_rejects_empty_must_have_keys() -> None:
    """Báo lỗi khi must_have_keys rỗng."""
    with pytest.raises(ValidationError):
        ConceptQuestion.model_validate(_valid_question_payload(must_have_keys=[]))


def test_red_flag_penalty_bounds_and_half_step() -> None:
    """Kiểm tra biên và bước nhảy 0.5 của penalty trong RedFlag."""
    valid = RedFlag(trap="Bẫy kỹ thuật phổ biến.", penalty=0.5, critical=False)
    assert valid.penalty == 0.5

    for invalid_penalty in (0.0, -1.0, 10.5, 1.3):
        with pytest.raises(ValidationError):
            RedFlag(trap="Bẫy kỹ thuật phổ biến.", penalty=invalid_penalty)


def test_must_have_key_rejects_non_positive_or_non_half_points() -> None:
    """MustHaveKey báo lỗi khi points <= 0, > 10 hoặc không phải bội số 0.5."""
    for invalid_points in (0.0, -0.5, 10.5, 2.25):
        with pytest.raises(ValidationError):
            MustHaveKey(key="Ý chính hợp lệ.", points=invalid_points)


@pytest.mark.parametrize(
    "overrides",
    [
        {"topic": "Other"},
        {"difficulty_tier": "expert"},
        {"unexpected_extra_field": "không được phép"},
    ],
)
def test_concept_question_rejects_invalid_enums_and_extra_fields(
    overrides: dict[str, object],
) -> None:
    """Báo lỗi khi topic/difficulty_tier sai tập hoặc xuất hiện trường lạ (extra='forbid')."""
    with pytest.raises(ValidationError):
        ConceptQuestion.model_validate(_valid_question_payload(**overrides))


def test_concept_question_review_status_rules() -> None:
    """Trạng thái 'reviewed' đòi hỏi đủ reviewed_by và reviewed_at; 'approved' bị từ chối."""
    with pytest.raises(ValidationError):
        ConceptQuestion.model_validate(_valid_question_payload(review_status="approved"))

    with pytest.raises(ValidationError):
        ConceptQuestion.model_validate(
            _valid_question_payload(
                review_status=REVIEWED_STATUS,
                reviewed_by=None,
                reviewed_at=datetime.now(UTC),
            )
        )

    with pytest.raises(ValidationError):
        ConceptQuestion.model_validate(
            _valid_question_payload(
                review_status=REVIEWED_STATUS,
                reviewed_by="human_reviewer",
                reviewed_at=None,
            )
        )

    reviewed = ConceptQuestion.model_validate(
        _valid_question_payload(
            review_status=REVIEWED_STATUS,
            reviewed_by="human_reviewer",
            reviewed_at=datetime.now(UTC),
        )
    )
    assert reviewed.review_status == REVIEWED_STATUS
    assert reviewed.reviewed_by == "human_reviewer"


def test_concept_question_bank_rejects_duplicate_ids() -> None:
    """ConceptQuestionBank báo lỗi khi hai câu hỏi trùng id."""
    q1 = _valid_question_payload(id="dup_question_01")
    q2 = _valid_question_payload(
        id="dup_question_01",
        question="Overfitting khác gì so với underfitting trong học máy?",
    )

    with pytest.raises(ValidationError):
        ConceptQuestionBank.model_validate({"schema_version": 1, "questions": [q1, q2]})


_SEALED_BASE_TIME = datetime(2026, 11, 22, 11, 0, tzinfo=UTC)


def _valid_candidate() -> CandidateInput:
    """Tạo CandidateInput giả phục vụ test state Agent 1."""
    return CandidateInput(
        jd_text="Tuyển thực tập sinh AI/ML có nền tảng học máy, PyTorch và xây dựng hệ thống RAG.",
        project_pitch=(
            "Dự án phân loại văn bản sử dụng PyTorch, chia tập chuẩn trước bước tiền xử lý dữ liệu."
        ),
        skills=["PyTorch", "scikit-learn"],
        technical_language="vi",
    )


def _valid_public_plan(*, include_intro_topic: bool = False) -> PublicInterviewPlan:
    """Tạo PublicInterviewPlan giả tối thiểu với 2 chủ đề kỹ thuật (và tùy chọn chủ đề intro)."""
    goals = [
        StageGoal(
            stage="intro_project",
            objective="Giới thiệu bản thân và dự án bằng tiếng Anh.",
            seed_question="Could you introduce yourself and explain your main ML project?",
        ),
        StageGoal(
            stage="project_deep_dive",
            objective="Đào sâu thiết kế dữ liệu, mô hình và đánh giá dự án.",
            seed_question=None,
        ),
        StageGoal(
            stage="skills",
            objective="Kiểm tra kỹ năng kỹ thuật đã khai báo.",
            seed_question="Bạn sử dụng PyTorch để kiểm tra gradient và debug loss như thế nào?",
        ),
        StageGoal(
            stage="technical",
            objective="Kiểm tra kiến thức cốt lõi và nâng cao theo JD.",
            seed_question=None,
        ),
        StageGoal(
            stage="jd_gap",
            objective="Kiểm tra bổ sung các yêu cầu JD chưa được trả lời.",
            seed_question=None,
        ),
        StageGoal(
            stage="scenario",
            objective="Giải quyết tình huống dữ liệu thực tế khi vận hành.",
            seed_question="Nếu dữ liệu thực tế lệch phân phối theo thời gian, bạn xử lý ra sao?",
        ),
    ]
    topics: list[TopicPublic] = []
    if include_intro_topic:
        topics.append(
            TopicPublic(
                topic_id="T0",
                name="Giới thiệu dự án",
                stage="intro_project",
                difficulty_tier=None,
                jd_requirement_ids=[],
                seed_question="Could you introduce your project architecture briefly?",
                probe_hints=["Hỏi thêm vai trò cá nhân trong dự án."],
            )
        )
    topics.extend(
        [
            TopicPublic(
                topic_id="T1",
                name="Chống rò rỉ dữ liệu",
                stage="technical",
                difficulty_tier="fundamental",
                jd_requirement_ids=["R1"],
                seed_question="Data leakage là gì và xuất hiện ở bước nào?",
                probe_hints=["Đào sâu thứ tự chia tập và tiền xử lý."],
            ),
            TopicPublic(
                topic_id="T2",
                name="Chia tập trong dự án",
                stage="project_deep_dive",
                difficulty_tier="fundamental",
                jd_requirement_ids=["R2"],
                seed_question=None,
                probe_hints=["Đào sâu cách đánh giá trên tập kiểm thử độc lập."],
            ),
        ]
    )
    return PublicInterviewPlan(
        technical_language="vi",
        jd_requirements=[
            JdRequirement(
                id="R1",
                summary="Hiểu rõ bản chất và cách phòng tránh data leakage.",
                evidence="Có kiến thức phòng tránh data leakage khi xây dựng pipeline.",
                topic="ML_Fundamentals",
                difficulty_tier="fundamental",
                importance="must",
            ),
            JdRequirement(
                id="R2",
                summary="Thiết kế được quy trình chia tập train/val/test hợp lý.",
                evidence="Thành thạo đánh giá mô hình trên dữ liệu thực tế.",
                topic="ML_Fundamentals",
                difficulty_tier="fundamental",
                importance="must",
            ),
        ],
        stage_plan=StagePlan(
            goals=goals,
            projects=["Pipeline phân loại văn bản đa nhãn dùng PyTorch."],
            skills=["PyTorch", "scikit-learn"],
        ),
        topics=topics,
        glossary=["PyTorch", "data leakage"],
    )


def _valid_topic_rubric_payload(topic_id: str = "T1", **overrides: object) -> dict[str, object]:
    """Tạo dữ liệu hợp lệ tối thiểu cho một TopicRubric (tổng điểm 4+3+3=10)."""
    payload: dict[str, object] = {
        "topic_id": topic_id,
        "core_technical_truth": (
            "Thông tin từ tập kiểm thử không được tham gia vào fit tiền xử lý hay chọn đặc trưng."
        ),
        "common_misconceptions_traps": [
            {
                "trap_id": "M1",
                "trap": "Chuẩn hóa toàn bộ dữ liệu trước khi chia tập train/test là đúng.",
                "penalty": 3.0,
                "critical": True,
            }
        ],
        "must_have_keys": [
            {"key_id": "K1", "key": "Chia tập trước khi fit scaler hoặc encoder.", "points": 4.0},
            {
                "key_id": "K2",
                "key": "Giải thích được vì sao điểm offline cao giả tạo.",
                "points": 3.0,
            },
            {
                "key_id": "K3",
                "key": "Dùng pipeline tách riêng bước transform tập val/test.",
                "points": 3.0,
            },
        ],
        "provenance": "generated",
        "source_question_id": None,
    }
    payload.update(overrides)
    return payload


def _valid_sealed_rubric(session_id: str = "sess_01") -> SealedRubric:
    """Tạo SealedRubric giả khớp hai chủ đề T1, T2."""
    return SealedRubric(
        session_id=session_id,
        topic_rubrics=[
            TopicRubric.model_validate(_valid_topic_rubric_payload("T1")),
            TopicRubric.model_validate(
                _valid_topic_rubric_payload(
                    "T2",
                    provenance="reviewed",
                    source_question_id="ml_data_leakage_01",
                )
            ),
        ],
        product_thinking=ProductThinkingRubric(
            criteria=[
                "Đo lường tác động của lỗi dữ liệu tới trải nghiệm người dùng cuối.",
                "Đánh đổi rõ ràng giữa độ chính xác và chi phí vận hành.",
            ]
        ),
    )


def _valid_transcript(session_id: str = "sess_01") -> Transcript:
    """Tạo Transcript giả gồm 2 lượt hỏi-đáp."""
    return Transcript(
        session_id=session_id,
        technical_language="vi",
        turns=[
            InterviewTurn(
                turn_id="turn_1",
                stage="technical",
                topic_id="T1",
                kind="main",
                main_question_index=1,
                question="Data leakage là gì?",
                answer_raw="Em chia tập train và test trước khi fit bộ chuẩn hóa dữ liệu.",
                jd_requirement_ids_answered=["R1"],
                asked_at=_SEALED_BASE_TIME,
                answered_at=_SEALED_BASE_TIME + timedelta(seconds=15),
            ),
            InterviewTurn(
                turn_id="turn_2",
                stage="project_deep_dive",
                topic_id="T2",
                kind="main",
                main_question_index=2,
                question="Bạn chia tập dữ liệu trong dự án ra sao?",
                answer_raw="Em tách 80/10/10 theo nhóm người dùng để tránh trùng lặp.",
                jd_requirement_ids_answered=["R2"],
                asked_at=_SEALED_BASE_TIME + timedelta(seconds=30),
                answered_at=_SEALED_BASE_TIME + timedelta(seconds=50),
            ),
        ],
    )


def test_rubric_key_and_rubric_trap_validation() -> None:
    """RubricKey và RubricTrap kiểm tra pattern id, bội số 0.5 và extra='forbid'."""
    valid_key = RubricKey(key_id="K1", key="Chia tập trước khi chuẩn hóa.", points=2.5)
    assert valid_key.points == 2.5

    valid_trap = RubricTrap(
        trap_id="M1",
        trap="Chuẩn hóa toàn bộ dữ liệu trước khi chia tập.",
        penalty=1.5,
        critical=True,
    )
    assert valid_trap.penalty == 1.5

    for bad_key in (
        {"key_id": "k1", "key": "Ý đúng hợp lệ.", "points": 2.5},
        {"key_id": "K1", "key": "Ý đúng hợp lệ.", "points": 2.3},
        {"key_id": "K1", "key": "Ý đúng hợp lệ.", "points": 2.5, "extra": 1},
    ):
        with pytest.raises(ValidationError):
            RubricKey.model_validate(bad_key)

    for bad_trap in (
        {"trap_id": "m1", "trap": "Bẫy hợp lệ.", "penalty": 1.5},
        {"trap_id": "T1", "trap": "Bẫy hợp lệ.", "penalty": 1.5},
        {"trap_id": "M1", "trap": "Bẫy hợp lệ.", "penalty": 1.3},
        {"trap_id": "M1", "trap": "Bẫy hợp lệ.", "penalty": 1.5, "extra": 1},
    ):
        with pytest.raises(ValidationError):
            RubricTrap.model_validate(bad_trap)


def test_topic_rubric_field_order_matches_reverse_generation() -> None:
    """Thứ tự field của TopicRubricDraft và TopicRubric đi theo truth -> traps -> keys."""
    assert list(TopicRubricDraft.model_fields)[:3] == [
        "core_technical_truth",
        "common_misconceptions_traps",
        "must_have_keys",
    ]
    assert list(TopicRubric.model_fields)[:4] == [
        "topic_id",
        "core_technical_truth",
        "common_misconceptions_traps",
        "must_have_keys",
    ]


def test_topic_rubric_draft_allows_unnormalized_and_non_half_step_points() -> None:
    """TopicRubricDraft không ép tổng 10 hoặc bội 0.5 nhưng vẫn kiểm biên trường."""
    draft = TopicRubricDraft(
        core_technical_truth="Phải chia dữ liệu trước khi tính thống kê chuẩn hóa.",
        common_misconceptions_traps=[
            DraftTrap(trap="Fit scaler trên toàn bộ tập dữ liệu.", penalty=1.25, critical=False)
        ],
        must_have_keys=[
            DraftKey(key="Ý cốt lõi thứ nhất.", points=3.3),
            DraftKey(key="Ý cốt lõi thứ hai.", points=3.3),
            DraftKey(key="Ý cốt lõi thứ ba.", points=3.3),
        ],
    )
    assert len(draft.must_have_keys) == 3

    for bad in (
        {
            "core_technical_truth": "quá ngắn",
            "common_misconceptions_traps": [],
            "must_have_keys": [{"key": "Ý đúng hợp lệ.", "points": 5.0}],
        },
        {
            "core_technical_truth": "Sự thật kỹ thuật đủ dài hợp lệ.",
            "common_misconceptions_traps": [],
            "must_have_keys": [],
        },
        {
            "core_technical_truth": "Sự thật kỹ thuật đủ dài hợp lệ.",
            "common_misconceptions_traps": [
                {"trap": "Bẫy số " + str(i), "penalty": 1.0} for i in range(7)
            ],
            "must_have_keys": [{"key": "Ý đúng hợp lệ.", "points": 5.0}],
        },
        {
            "core_technical_truth": "Sự thật kỹ thuật đủ dài hợp lệ.",
            "common_misconceptions_traps": [],
            "must_have_keys": [{"key": "Ý đúng hợp lệ.", "points": 0.0}],
        },
        {
            "core_technical_truth": "Sự thật kỹ thuật đủ dài hợp lệ.",
            "common_misconceptions_traps": [],
            "must_have_keys": [{"key": "Ý đúng hợp lệ.", "points": 10.5}],
        },
    ):
        with pytest.raises(ValidationError):
            TopicRubricDraft.model_validate(bad)


def test_topic_rubric_valid_and_validation_rules() -> None:
    """TopicRubric ép tổng key = 10, không trùng key_id/trap_id và nguồn khi reviewed."""
    generated = TopicRubric.model_validate(_valid_topic_rubric_payload())
    assert generated.provenance == "generated"
    assert generated.source_question_id is None

    reviewed = TopicRubric.model_validate(
        _valid_topic_rubric_payload(provenance="reviewed", source_question_id="ml_leakage_01")
    )
    assert reviewed.source_question_id == "ml_leakage_01"

    bad_cases: list[dict[str, object]] = [
        _valid_topic_rubric_payload(
            must_have_keys=[
                {"key_id": "K1", "key": "Ý một đủ dài.", "points": 4.0},
                {"key_id": "K2", "key": "Ý hai đủ dài.", "points": 3.0},
                {"key_id": "K3", "key": "Ý ba đủ dài.", "points": 2.5},
            ]
        ),
        _valid_topic_rubric_payload(
            must_have_keys=[
                {"key_id": "K1", "key": "Ý một đủ dài.", "points": 5.0},
                {"key_id": "K1", "key": "Ý hai trùng mã.", "points": 5.0},
            ]
        ),
        _valid_topic_rubric_payload(
            common_misconceptions_traps=[
                {"trap_id": "M1", "trap": "Bẫy thứ nhất.", "penalty": 2.0},
                {"trap_id": "M1", "trap": "Bẫy thứ hai trùng mã.", "penalty": 2.0},
            ]
        ),
        _valid_topic_rubric_payload(provenance="reviewed", source_question_id=None),
        _valid_topic_rubric_payload(provenance="reviewed", source_question_id="Bad-ID"),
        _valid_topic_rubric_payload(core_technical_truth=None),
    ]
    for bad in bad_cases:
        with pytest.raises(ValidationError):
            TopicRubric.model_validate(bad)


def test_product_thinking_rubric_bounds() -> None:
    """ProductThinkingRubric yêu cầu 1..8 tiêu chí dài 5..200 ký tự và extra='forbid'."""
    valid = ProductThinkingRubric(criteria=["Đánh giá tác động lên độ trễ cho người dùng."])
    assert len(valid.criteria) == 1

    for bad in (
        {"criteria": []},
        {"criteria": ["Tiêu chí hợp lệ số " + str(i) for i in range(9)]},
        {"criteria": ["ít"]},
        {"criteria": ["c" * 201]},
        {"criteria": ["Tiêu chí hợp lệ đủ dài."], "extra": 1},
    ):
        with pytest.raises(ValidationError):
            ProductThinkingRubric.model_validate(bad)


def test_sealed_rubric_unique_topics_and_rubric_for() -> None:
    """SealedRubric không cho trùng topic_id và rubric_for ném KeyError nếu không có chủ đề."""
    sealed = _valid_sealed_rubric()
    assert sealed.rubric_for("T1").topic_id == "T1"
    with pytest.raises(KeyError):
        sealed.rubric_for("T9")

    with pytest.raises(ValidationError):
        SealedRubric(
            session_id="sess_01",
            topic_rubrics=[
                TopicRubric.model_validate(_valid_topic_rubric_payload("T1")),
                TopicRubric.model_validate(_valid_topic_rubric_payload("T1")),
            ],
            product_thinking=ProductThinkingRubric(criteria=["Tiêu chí sản phẩm hợp lệ."]),
        )

    with pytest.raises(ValidationError):
        SealedRubric(
            session_id="sess_01",
            topic_rubrics=[],
            product_thinking=ProductThinkingRubric(criteria=["Tiêu chí sản phẩm hợp lệ."]),
        )


def test_check_rubric_matches_plan_allows_unscored_intro_stage_without_rubric() -> None:
    """check_rubric_matches_plan bỏ qua chủ đề thuộc UNSCORED_STAGES (intro_project)."""
    plan = _valid_public_plan(include_intro_topic=True)
    rubric = _valid_sealed_rubric()

    check_rubric_matches_plan(plan, rubric)


def test_check_rubric_matches_plan_raises_on_extra_or_missing_scored_topic() -> None:
    """check_rubric_matches_plan raise ValueError khi rubric dư hoặc thiếu chủ đề được chấm."""
    plan = _valid_public_plan()
    rubric_with_extra = SealedRubric(
        session_id="sess_01",
        topic_rubrics=[
            TopicRubric.model_validate(_valid_topic_rubric_payload("T1")),
            TopicRubric.model_validate(_valid_topic_rubric_payload("T2")),
            TopicRubric.model_validate(_valid_topic_rubric_payload("T3")),
        ],
        product_thinking=ProductThinkingRubric(criteria=["Tiêu chí sản phẩm hợp lệ."]),
    )
    with pytest.raises(ValueError):
        check_rubric_matches_plan(plan, rubric_with_extra)

    rubric_missing_t2 = SealedRubric(
        session_id="sess_01",
        topic_rubrics=[TopicRubric.model_validate(_valid_topic_rubric_payload("T1"))],
        product_thinking=ProductThinkingRubric(criteria=["Tiêu chí sản phẩm hợp lệ."]),
    )
    with pytest.raises(ValueError):
        check_rubric_matches_plan(plan, rubric_missing_t2)


def test_turn_assignment_valid_multi_topic_and_validation() -> None:
    """TurnAssignment cho phép gán nhiều chủ đề nhưng chặn rỗng, trùng lặp và id sai."""
    assignment = TurnAssignment(turn_id="turn_1", topic_ids=["T1", "T2"])
    assert assignment.topic_ids == ["T1", "T2"]

    for bad in (
        {"turn_id": "turn_1", "topic_ids": []},
        {"turn_id": "turn_1", "topic_ids": ["T1", "T1"]},
        {"turn_id": "turn_1", "topic_ids": ["X1"]},
    ):
        with pytest.raises(ValidationError):
            TurnAssignment.model_validate(bad)


def test_key_verdict_field_order_and_evidence_rules() -> None:
    """KeyVerdict đặt bằng chứng trước kết luận và bắt buộc turn_id + evidence_quote khi matched."""
    assert list(KeyVerdict.model_fields) == [
        "key_id",
        "turn_id",
        "evidence_quote",
        "matched",
    ]

    unmatched = KeyVerdict(key_id="K1", turn_id=None, evidence_quote=None, matched=False)
    assert unmatched.matched is False

    matched = KeyVerdict(
        key_id="K1",
        turn_id="turn_1",
        evidence_quote="Em chia tập trước khi fit scaler.",
        matched=True,
    )
    assert matched.matched is True

    for bad in (
        {"key_id": "K1", "turn_id": "turn_1", "evidence_quote": None, "matched": True},
        {"key_id": "K1", "turn_id": "turn_1", "evidence_quote": "", "matched": True},
        {"key_id": "K1", "turn_id": None, "evidence_quote": "Có trích dẫn.", "matched": True},
        {"key_id": "K1", "turn_id": "turn_1", "evidence_quote": "q" * 501, "matched": True},
    ):
        with pytest.raises(ValidationError):
            KeyVerdict.model_validate(bad)


def test_trap_verdict_field_order_and_consistency_rules() -> None:
    """TrapVerdict giữ thứ tự bằng chứng trước kết luận và ràng buộc nhất quán các cờ bẫy."""
    assert list(TrapVerdict.model_fields) == [
        "trap_id",
        "turn_id",
        "evidence_quote",
        "triggered",
        "followup_turn_id",
        "followup_quote",
        "self_corrected",
        "defended_after_probe",
    ]

    clean = TrapVerdict(trap_id="M1", turn_id=None, evidence_quote=None, triggered=False)
    assert clean.self_corrected is False
    assert clean.defended_after_probe is False
    assert clean.followup_turn_id is None
    assert clean.followup_quote is None

    self_corrected = TrapVerdict(
        trap_id="M1",
        turn_id="turn_1",
        evidence_quote="Lúc đầu em nói nhầm nhưng đúng ra phải fit trên train.",
        triggered=True,
        followup_turn_id="turn_2",
        followup_quote="Em xin lỗi, đúng là phải fit scaler chỉ trên tập train.",
        self_corrected=True,
        defended_after_probe=False,
    )
    assert self_corrected.self_corrected is True

    defended = TrapVerdict(
        trap_id="M1",
        turn_id="turn_1",
        evidence_quote="Em vẫn giữ nguyên chuẩn hóa toàn bộ trước khi chia.",
        triggered=True,
        followup_turn_id="turn_2",
        followup_quote="Không, em vẫn nghĩ chuẩn hóa toàn bộ trước khi chia là đúng.",
        self_corrected=False,
        defended_after_probe=True,
    )
    assert defended.defended_after_probe is True

    for bad in (
        {
            "trap_id": "M1",
            "turn_id": None,
            "evidence_quote": None,
            "triggered": False,
            "self_corrected": True,
        },
        {
            "trap_id": "M1",
            "turn_id": None,
            "evidence_quote": None,
            "triggered": False,
            "defended_after_probe": True,
        },
        {
            "trap_id": "M1",
            "turn_id": "turn_1",
            "evidence_quote": "Trích dẫn đầy đủ.",
            "triggered": True,
            "self_corrected": True,
            "defended_after_probe": True,
        },
        {
            "trap_id": "M1",
            "turn_id": None,
            "evidence_quote": "Trích dẫn đầy đủ.",
            "triggered": True,
        },
        {
            "trap_id": "M1",
            "turn_id": "turn_1",
            "evidence_quote": None,
            "triggered": True,
        },
    ):
        with pytest.raises(ValidationError):
            TrapVerdict.model_validate(bad)


def test_topic_judgement_rejects_duplicate_verdict_ids_and_stt_overflow() -> None:
    """TopicJudgement chặn trùng key_id/trap_id và giới hạn suspected_stt_errors."""
    with pytest.raises(ValidationError):
        TopicJudgement(
            topic_id="T1",
            key_verdicts=[
                KeyVerdict(key_id="K1", turn_id=None, evidence_quote=None, matched=False),
                KeyVerdict(key_id="K1", turn_id=None, evidence_quote=None, matched=False),
            ],
            trap_verdicts=[],
        )

    with pytest.raises(ValidationError):
        TopicJudgement(
            topic_id="T1",
            key_verdicts=[],
            trap_verdicts=[
                TrapVerdict(trap_id="M1", turn_id=None, evidence_quote=None, triggered=False),
                TrapVerdict(trap_id="M1", turn_id=None, evidence_quote=None, triggered=False),
            ],
        )

    with pytest.raises(ValidationError):
        TopicJudgement(
            topic_id="T1",
            key_verdicts=[],
            trap_verdicts=[],
            suspected_stt_errors=[f"stt_{i}" for i in range(11)],
        )

    with pytest.raises(ValidationError):
        TopicJudgement(
            topic_id="T1",
            key_verdicts=[],
            trap_verdicts=[],
            suspected_stt_errors=["s" * 121],
        )


def test_topic_score_result_bounds_and_critical_cap() -> None:
    """TopicScoreResult kiểm biên 0..10, gained/lost >= 0 và chặn <= 5.0 khi capped_by_critical."""
    capped = TopicScoreResult(
        topic_id="T1",
        score=5.0,
        gained=7.0,
        lost=2.0,
        capped_by_critical=True,
        matched_key_ids=["K1", "K2"],
        triggered_trap_ids=["M1"],
        provenance="generated",
    )
    assert capped.score == 5.0

    for bad in (
        {
            "topic_id": "T1",
            "score": 6.0,
            "gained": 7.0,
            "lost": 1.0,
            "capped_by_critical": True,
            "matched_key_ids": ["K1"],
            "triggered_trap_ids": ["M1"],
            "provenance": "generated",
        },
        {
            "topic_id": "T1",
            "score": 10.5,
            "gained": 10.5,
            "lost": 0.0,
            "capped_by_critical": False,
            "matched_key_ids": ["K1"],
            "triggered_trap_ids": [],
            "provenance": "generated",
        },
        {
            "topic_id": "T1",
            "score": -0.1,
            "gained": 0.0,
            "lost": 0.1,
            "capped_by_critical": False,
            "matched_key_ids": [],
            "triggered_trap_ids": [],
            "provenance": "generated",
        },
        {
            "topic_id": "T1",
            "score": 0.0,
            "gained": -0.5,
            "lost": 0.0,
            "capped_by_critical": False,
            "matched_key_ids": [],
            "triggered_trap_ids": [],
            "provenance": "generated",
        },
        {
            "topic_id": "T1",
            "score": 0.0,
            "gained": 0.0,
            "lost": -0.5,
            "capped_by_critical": False,
            "matched_key_ids": [],
            "triggered_trap_ids": [],
            "provenance": "generated",
        },
    ):
        with pytest.raises(ValidationError):
            TopicScoreResult.model_validate(bad)


def test_academic_planner_evaluator_state_minimal_and_full_valid() -> None:
    """AcademicPlannerEvaluatorState hợp lệ từ trạng thái chỉ có candidate tới đầy đủ kết quả."""
    minimal = AcademicPlannerEvaluatorState(session_id="sess_01", candidate=_valid_candidate())
    assert minimal.plan is None
    assert minimal.rubric is None
    assert minimal.transcript is None

    full = AcademicPlannerEvaluatorState(
        session_id="sess_01",
        candidate=_valid_candidate(),
        plan=_valid_public_plan(),
        rubric=_valid_sealed_rubric("sess_01"),
        transcript=_valid_transcript("sess_01"),
        turn_assignments=[TurnAssignment(turn_id="turn_1", topic_ids=["T1"])],
        judgements=[
            TopicJudgement(
                topic_id="T1",
                key_verdicts=[
                    KeyVerdict(
                        key_id="K1",
                        turn_id="turn_1",
                        evidence_quote="Em chia tập trước khi fit bộ chuẩn hóa.",
                        matched=True,
                    )
                ],
                trap_verdicts=[
                    TrapVerdict(trap_id="M1", turn_id=None, evidence_quote=None, triggered=False)
                ],
            )
        ],
        topic_scores=[
            TopicScoreResult(
                topic_id="T1",
                score=4.0,
                gained=4.0,
                lost=0.0,
                capped_by_critical=False,
                matched_key_ids=["K1"],
                triggered_trap_ids=[],
                provenance="generated",
            )
        ],
    )
    assert full.topic_scores[0].score == 4.0


def test_academic_planner_evaluator_state_rejects_cross_field_inconsistencies() -> None:
    """AcademicPlannerEvaluatorState kiểm tính nhất quán session_id, rubric, plan và transcript."""
    candidate = _valid_candidate()
    plan = _valid_public_plan()
    rubric = _valid_sealed_rubric("sess_01")
    transcript = _valid_transcript("sess_01")

    # rubric.session_id khác
    with pytest.raises(ValidationError):
        AcademicPlannerEvaluatorState(
            session_id="sess_01",
            candidate=candidate,
            rubric=_valid_sealed_rubric("sess_other"),
        )

    # transcript.session_id khác
    with pytest.raises(ValidationError):
        AcademicPlannerEvaluatorState(
            session_id="sess_01",
            candidate=candidate,
            transcript=_valid_transcript("sess_other"),
        )

    # plan và rubric không khớp chủ đề
    rubric_missing_t2 = SealedRubric(
        session_id="sess_01",
        topic_rubrics=[TopicRubric.model_validate(_valid_topic_rubric_payload("T1"))],
        product_thinking=ProductThinkingRubric(criteria=["Tiêu chí sản phẩm hợp lệ."]),
    )
    with pytest.raises(ValidationError):
        AcademicPlannerEvaluatorState(
            session_id="sess_01",
            candidate=candidate,
            plan=plan,
            rubric=rubric_missing_t2,
        )

    # judgements khi rubric=None
    sample_judgement = TopicJudgement(
        topic_id="T1",
        key_verdicts=[KeyVerdict(key_id="K1", turn_id=None, evidence_quote=None, matched=False)],
        trap_verdicts=[],
    )
    with pytest.raises(ValidationError):
        AcademicPlannerEvaluatorState(
            session_id="sess_01",
            candidate=candidate,
            judgements=[sample_judgement],
        )

    # topic_scores khi rubric=None
    sample_score = TopicScoreResult(
        topic_id="T1",
        score=4.0,
        gained=4.0,
        lost=0.0,
        capped_by_critical=False,
        matched_key_ids=["K1"],
        triggered_trap_ids=[],
        provenance="generated",
    )
    with pytest.raises(ValidationError):
        AcademicPlannerEvaluatorState(
            session_id="sess_01",
            candidate=candidate,
            topic_scores=[sample_score],
        )

    # topic_id trong judgement hoặc topic_scores không nằm trong rubric
    with pytest.raises(ValidationError):
        AcademicPlannerEvaluatorState(
            session_id="sess_01",
            candidate=candidate,
            rubric=rubric,
            judgements=[
                TopicJudgement(topic_id="T9", key_verdicts=[], trap_verdicts=[]),
            ],
        )
    with pytest.raises(ValidationError):
        AcademicPlannerEvaluatorState(
            session_id="sess_01",
            candidate=candidate,
            rubric=rubric,
            topic_scores=[sample_score.model_copy(update={"topic_id": "T9"})],
        )

    # key_id="K9" hoặc trap_id="M9" không thuộc rubric chủ đề T1
    with pytest.raises(ValidationError):
        AcademicPlannerEvaluatorState(
            session_id="sess_01",
            candidate=candidate,
            rubric=rubric,
            judgements=[
                TopicJudgement(
                    topic_id="T1",
                    key_verdicts=[
                        KeyVerdict(key_id="K9", turn_id=None, evidence_quote=None, matched=False)
                    ],
                    trap_verdicts=[],
                )
            ],
        )
    with pytest.raises(ValidationError):
        AcademicPlannerEvaluatorState(
            session_id="sess_01",
            candidate=candidate,
            rubric=rubric,
            judgements=[
                TopicJudgement(
                    topic_id="T1",
                    key_verdicts=[],
                    trap_verdicts=[
                        TrapVerdict(
                            trap_id="M9", turn_id=None, evidence_quote=None, triggered=False
                        )
                    ],
                )
            ],
        )

    # turn_assignments khi transcript=None hoặc trỏ tới turn_id không tồn tại
    with pytest.raises(ValidationError):
        AcademicPlannerEvaluatorState(
            session_id="sess_01",
            candidate=candidate,
            turn_assignments=[TurnAssignment(turn_id="turn_1", topic_ids=["T1"])],
        )
    with pytest.raises(ValidationError):
        AcademicPlannerEvaluatorState(
            session_id="sess_01",
            candidate=candidate,
            transcript=transcript,
            turn_assignments=[TurnAssignment(turn_id="turn_missing", topic_ids=["T1"])],
        )


def test_check_rubric_matches_plan_rejects_rubric_for_intro_project_topic() -> None:
    """check_rubric_matches_plan và state Agent 1 từ chối rubric cho chủ đề intro_project."""
    plan = _valid_public_plan(include_intro_topic=True)
    rubric_with_intro = SealedRubric(
        session_id="sess_01",
        topic_rubrics=[
            TopicRubric.model_validate(_valid_topic_rubric_payload("T0")),
            TopicRubric.model_validate(_valid_topic_rubric_payload("T1")),
            TopicRubric.model_validate(_valid_topic_rubric_payload("T2")),
        ],
        product_thinking=ProductThinkingRubric(criteria=["Tiêu chí sản phẩm hợp lệ."]),
    )

    with pytest.raises(ValueError):
        check_rubric_matches_plan(plan, rubric_with_intro)

    with pytest.raises(ValidationError):
        AcademicPlannerEvaluatorState(
            session_id="sess_01",
            candidate=_valid_candidate(),
            plan=plan,
            rubric=rubric_with_intro,
        )


def test_trap_verdict_followup_evidence_rules() -> None:
    """TrapVerdict ép bằng chứng follow-up khi tự sửa/bảo vệ và cấm khi hai cờ đều sai."""
    valid = TrapVerdict(
        trap_id="M1",
        turn_id="t3",
        evidence_quote="LoRA làm mô hình suy luận nhanh hơn.",
        triggered=True,
        followup_turn_id="t4",
        followup_quote="À em nhầm, tốc độ suy luận gần như giữ nguyên.",
        self_corrected=True,
    )
    assert valid.followup_turn_id == "t4"

    for bad in (
        {
            "trap_id": "M1",
            "turn_id": "t3",
            "evidence_quote": "LoRA làm mô hình suy luận nhanh hơn.",
            "triggered": True,
            "self_corrected": True,
        },
        {
            "trap_id": "M1",
            "turn_id": "t3",
            "evidence_quote": "LoRA làm mô hình suy luận nhanh hơn.",
            "triggered": True,
            "defended_after_probe": True,
        },
        {
            "trap_id": "M1",
            "turn_id": "t3",
            "evidence_quote": "LoRA làm mô hình suy luận nhanh hơn.",
            "triggered": True,
            "followup_turn_id": "t4",
            "self_corrected": True,
        },
        {
            "trap_id": "M1",
            "turn_id": "t3",
            "evidence_quote": "LoRA làm mô hình suy luận nhanh hơn.",
            "triggered": True,
            "followup_turn_id": "t4",
            "self_corrected": False,
            "defended_after_probe": False,
        },
        {
            "trap_id": "M1",
            "turn_id": None,
            "evidence_quote": None,
            "triggered": False,
            "followup_quote": "Trích dẫn dư thừa.",
        },
        {
            "trap_id": "M1",
            "turn_id": "t3",
            "evidence_quote": "LoRA làm mô hình suy luận nhanh hơn.",
            "triggered": True,
            "followup_turn_id": "t3",
            "followup_quote": "Trùng lượt với lượt dính bẫy.",
            "self_corrected": True,
        },
    ):
        with pytest.raises(ValidationError):
            TrapVerdict.model_validate(bad)


def test_topic_score_result_formula_gained_bound_and_unique_ids() -> None:
    """TopicScoreResult kiểm công thức score, trần gained <= 10 và danh sách id không trùng."""
    for score, gained, lost, capped in (
        (7.0, 10.0, 3.0, False),
        (5.0, 10.0, 3.0, True),
        (0.0, 4.0, 5.0, False),
        (4.0, 4.0, 0.0, True),
    ):
        item = TopicScoreResult(
            topic_id="T1",
            score=score,
            gained=gained,
            lost=lost,
            capped_by_critical=capped,
            matched_key_ids=["K1"],
            triggered_trap_ids=[],
            provenance="generated",
        )
        assert item.score == score

    for bad in (
        {
            "topic_id": "T1",
            "score": 6.0,
            "gained": 10.0,
            "lost": 3.0,
            "capped_by_critical": False,
            "matched_key_ids": ["K1"],
            "triggered_trap_ids": [],
            "provenance": "generated",
        },
        {
            "topic_id": "T1",
            "score": 10.0,
            "gained": 10.5,
            "lost": 0.5,
            "capped_by_critical": False,
            "matched_key_ids": ["K1"],
            "triggered_trap_ids": [],
            "provenance": "generated",
        },
        {
            "topic_id": "T1",
            "score": 4.0,
            "gained": 4.0,
            "lost": 0.0,
            "capped_by_critical": False,
            "matched_key_ids": ["K1", "K1"],
            "triggered_trap_ids": [],
            "provenance": "generated",
        },
        {
            "topic_id": "T1",
            "score": 1.0,
            "gained": 4.0,
            "lost": 3.0,
            "capped_by_critical": False,
            "matched_key_ids": ["K1"],
            "triggered_trap_ids": ["M1", "M1"],
            "provenance": "generated",
        },
    ):
        with pytest.raises(ValidationError):
            TopicScoreResult.model_validate(bad)


def test_check_evaluation_consistency_and_state_reject_duplicates_and_unknown_refs() -> None:
    """check_evaluation_consistency và state chặn trùng id, thiếu lượt và mã ngoài rubric."""
    candidate = _valid_candidate()
    rubric = _valid_sealed_rubric("sess_01")
    base_transcript = _valid_transcript("sess_01")
    probe_turn = InterviewTurn(
        turn_id="turn_2_probe",
        stage="project_deep_dive",
        topic_id="T2",
        kind="probe",
        main_question_index=2,
        probe_type="counter_example",
        question="Nếu không tách theo nhóm người dùng thì sao?",
        answer_raw="Dữ liệu cùng người dùng sẽ lọt sang tập test.",
        asked_at=_SEALED_BASE_TIME + timedelta(seconds=60),
        answered_at=_SEALED_BASE_TIME + timedelta(seconds=75),
    )
    transcript = base_transcript.model_copy(update={"turns": [*base_transcript.turns, probe_turn]})

    valid_assignments = [
        TurnAssignment(turn_id="turn_1", topic_ids=["T1"]),
        TurnAssignment(turn_id="turn_2", topic_ids=["T2"]),
    ]
    valid_judgement_t1 = TopicJudgement(
        topic_id="T1",
        key_verdicts=[
            KeyVerdict(
                key_id="K1",
                turn_id="turn_1",
                evidence_quote="chia tập train và test trước",
                matched=True,
            )
        ],
        trap_verdicts=[
            TrapVerdict(trap_id="M1", turn_id=None, evidence_quote=None, triggered=False)
        ],
    )
    valid_judgement_t2 = TopicJudgement(
        topic_id="T2",
        key_verdicts=[
            KeyVerdict(
                key_id="K1",
                turn_id="turn_2",
                evidence_quote="tách 80/10/10 theo nhóm",
                matched=True,
            )
        ],
        trap_verdicts=[
            TrapVerdict(
                trap_id="M1",
                turn_id="turn_2",
                evidence_quote="tránh trùng lặp",
                triggered=True,
                followup_turn_id="turn_2_probe",
                followup_quote="lọt sang tập test",
                self_corrected=True,
            )
        ],
    )
    valid_score_t1 = TopicScoreResult(
        topic_id="T1",
        score=4.0,
        gained=4.0,
        lost=0.0,
        capped_by_critical=False,
        matched_key_ids=["K1"],
        triggered_trap_ids=[],
        provenance="generated",
    )

    check_evaluation_consistency(
        rubric,
        transcript,
        valid_assignments,
        [valid_judgement_t1, valid_judgement_t2],
        [valid_score_t1],
    )

    def _assert_both_fail(
        *,
        assignments: list[TurnAssignment] | None = None,
        judgements: list[TopicJudgement] | None = None,
        scores: list[TopicScoreResult] | None = None,
    ) -> None:
        assignments = valid_assignments if assignments is None else assignments
        judgements = [valid_judgement_t1] if judgements is None else judgements
        scores = [valid_score_t1] if scores is None else scores
        with pytest.raises(ValueError):
            check_evaluation_consistency(rubric, transcript, assignments, judgements, scores)
        with pytest.raises(ValidationError):
            AcademicPlannerEvaluatorState(
                session_id="sess_01",
                candidate=candidate,
                rubric=rubric,
                transcript=transcript,
                turn_assignments=assignments,
                judgements=judgements,
                topic_scores=scores,
            )

    # Hai judgement cùng T2
    _assert_both_fail(judgements=[valid_judgement_t2, valid_judgement_t2])

    # Verdict turn_id="t99" không có trong transcript
    _assert_both_fail(
        judgements=[
            TopicJudgement(
                topic_id="T1",
                key_verdicts=[
                    KeyVerdict(key_id="K1", turn_id="t99", evidence_quote="bịa", matched=True)
                ],
                trap_verdicts=[],
            )
        ]
    )

    # Verdict followup_turn_id="t99" không có trong transcript
    _assert_both_fail(
        judgements=[
            TopicJudgement(
                topic_id="T1",
                key_verdicts=[],
                trap_verdicts=[
                    TrapVerdict(
                        trap_id="M1",
                        turn_id="turn_1",
                        evidence_quote="bẫy",
                        triggered=True,
                        followup_turn_id="t99",
                        followup_quote="sửa",
                        self_corrected=True,
                    )
                ],
            )
        ]
    )

    # topic_scores trùng topic_id
    _assert_both_fail(scores=[valid_score_t1, valid_score_t1])

    # matched_key_ids=["K9"] và triggered_trap_ids=["M9"] không thuộc rubric
    _assert_both_fail(
        scores=[valid_score_t1.model_copy(update={"matched_key_ids": ["K9"]})],
    )
    _assert_both_fail(
        scores=[
            TopicScoreResult(
                topic_id="T1",
                score=1.0,
                gained=4.0,
                lost=3.0,
                capped_by_critical=False,
                matched_key_ids=["K1"],
                triggered_trap_ids=["M9"],
                provenance="generated",
            )
        ],
    )

    # Hai TurnAssignment cùng turn_id hoặc topic_id ngoài rubric
    _assert_both_fail(
        assignments=[
            TurnAssignment(turn_id="turn_1", topic_ids=["T1"]),
            TurnAssignment(turn_id="turn_1", topic_ids=["T2"]),
        ]
    )
    _assert_both_fail(
        assignments=[TurnAssignment(turn_id="turn_1", topic_ids=["T9"])],
    )
