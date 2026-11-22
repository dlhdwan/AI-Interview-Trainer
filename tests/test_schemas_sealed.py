"""Unit tests cho các schema rubric niêm phong trong `src.schemas.sealed`."""

from datetime import UTC, datetime

import pytest
from pydantic import ValidationError

from src.schemas.public import REVIEWED_STATUS, SourceRef
from src.schemas.sealed import ConceptQuestion, ConceptQuestionBank, MustHaveKey, RedFlag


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
