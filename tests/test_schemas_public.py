"""Unit tests cho các schema công khai trong `src.schemas.public`."""

from datetime import UTC, datetime

import pytest
from pydantic import ValidationError

from src.schemas.public import (
    REVIEWED_STATUS,
    ProbingPattern,
    ProbingPatternBank,
    ProbingTemplate,
    ReviewInfo,
    SourceRef,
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
