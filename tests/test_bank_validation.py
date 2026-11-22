"""Unit tests cho kiểm tra kho JSON trong `src.agent1_evaluator.bank_validation`."""

import json
import unicodedata
from pathlib import Path

import pytest

from src.agent1_evaluator.bank_validation import (
    load_concept_bank,
    load_probing_bank,
    validate_bank_files,
)
from src.core.errors import BankValidationError
from src.schemas.public import REVIEWED_STATUS


def _make_concept_item(item_id: str = "ml_q1", **overrides: object) -> dict[str, object]:
    """Tạo một bản ghi câu hỏi giả hợp lệ dạng dict JSON (không import sealed)."""
    item: dict[str, object] = {
        "id": item_id,
        "topic": "ML_Fundamentals",
        "difficulty_tier": "fundamental",
        "question": f"Câu hỏi kỹ thuật giả số {item_id} về học máy?",
        "must_have_keys": [
            {"key": "Giải thích đúng bản chất phân tách tập train và test.", "points": 5.0},
            {"key": "Nêu ví dụ cụ thể về đánh giá tổng quát hóa.", "points": 5.0},
        ],
        "red_flags": [
            {
                "trap": "Dùng nhãn tập kiểm thử để chọn đặc trưng là bình thường.",
                "penalty": 3.0,
                "critical": True,
            }
        ],
        "review_status": "draft",
        "reviewed_by": None,
        "reviewed_at": None,
        "source": None,
    }
    item.update(overrides)
    return item


def _make_pattern_item(
    pattern_id: str,
    category: str,
    **overrides: object,
) -> dict[str, object]:
    """Tạo một bản ghi ProbingPattern giả hợp lệ dạng dict JSON."""
    item: dict[str, object] = {
        "id": pattern_id,
        "category": category,
        "intent": f"Tìm hiểu quyết định kỹ thuật liên quan nhóm {category}.",
        "review_status": "draft",
        "reviewed_by": None,
        "reviewed_at": None,
        "templates": [
            {
                "lang": "vi",
                "text": f"Bạn đã thiết kế quy trình xử lý cho khía cạnh {category} như thế nào?",
            },
            {
                "lang": "en",
                "text": f"How did you handle design trade-offs around {category} in your project?",
            },
        ],
    }
    item.update(overrides)
    return item


def _valid_four_patterns() -> list[dict[str, object]]:
    """Tạo đủ 4 pattern đại diện cho 4 category chuẩn."""
    return [
        _make_pattern_item("p_leak", "data_leakage"),
        _make_pattern_item("p_base", "model_baseline"),
        _make_pattern_item("p_loss", "loss_metric"),
        _make_pattern_item("p_fail", "failure_practicality"),
    ]


def _write_json(path: Path, payload: dict[str, object]) -> Path:
    """Ghi payload JSON UTF-8 vào đĩa."""
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    return path


def test_validate_bank_files_valid_returns_counts_and_single_ocr_warning(tmp_path: Path) -> None:
    """Kho hợp lệ (2 câu, 4 pattern) không có error, đếm đúng và chỉ 1 warning khi ocr_dir=None."""
    concept_path = _write_json(
        tmp_path / "concept_questions.json",
        {
            "schema_version": 1,
            "questions": [
                _make_concept_item("ml_q1", topic="ML_Fundamentals", difficulty_tier="fundamental"),
                _make_concept_item(
                    "rag_q2",
                    topic="GenAI_RAG_Agents",
                    difficulty_tier="advanced",
                    question="Hybrid retrieval giải quyết hạn chế nào của dense search thuần túy?",
                ),
            ],
        },
    )
    patterns_path = _write_json(
        tmp_path / "project_probing_patterns.json",
        {"schema_version": 1, "patterns": _valid_four_patterns()},
    )

    report = validate_bank_files(concept_path, patterns_path, ocr_dir=None)

    assert report.has_errors is False
    assert report.counts_by_topic == {"ML_Fundamentals": 1, "GenAI_RAG_Agents": 1}
    assert report.counts_by_tier == {"fundamental": 1, "advanced": 1}
    assert report.counts_by_status == {"draft": 2}
    assert report.pattern_counts_by_category == {
        "data_leakage": 1,
        "model_baseline": 1,
        "loss_metric": 1,
        "failure_practicality": 1,
    }
    warnings = [issue for issue in report.issues if issue.level == "warning"]
    assert len(warnings) == 1


@pytest.mark.parametrize(
    ("questions", "expected_item_id"),
    [
        # Tổng điểm khác 10
        (
            [
                _make_concept_item(
                    "bad_sum",
                    must_have_keys=[{"key": "Thiếu điểm chuẩn hóa 10.", "points": 6.0}],
                )
            ],
            "bad_sum",
        ),
        # Topic ngoài tập
        ([_make_concept_item("bad_topic", topic="Unknown_Topic")], "bad_topic"),
        # Trạng thái reviewed nhưng thiếu reviewed_at
        (
            [
                _make_concept_item(
                    "bad_review",
                    review_status=REVIEWED_STATUS,
                    reviewed_by="reviewer",
                    reviewed_at=None,
                )
            ],
            "bad_review",
        ),
        # source.file lạ không có trong registry
        (
            [
                _make_concept_item(
                    "bad_file",
                    source={"file": "Not_In_Registry.pdf", "page": 1, "question_label": None},
                )
            ],
            "bad_file",
        ),
        # source.page vượt quá page_count (17 của AI_Engineer_Interview_Notes.pdf)
        (
            [
                _make_concept_item(
                    "bad_page",
                    source={
                        "file": "AI_Engineer_Interview_Notes.pdf",
                        "page": 99,
                        "question_label": "Q?",
                    },
                )
            ],
            "bad_page",
        ),
        # Nguồn không đánh số nhưng lại gán Q1
        (
            [
                _make_concept_item(
                    "bad_label_mode",
                    source={
                        "file": "AI_Engineer_Interview_Notes.pdf",
                        "page": 1,
                        "question_label": "Q1",
                    },
                )
            ],
            "bad_label_mode",
        ),
    ],
)
def test_validate_bank_files_reports_concept_errors_with_item_id(
    tmp_path: Path,
    questions: list[dict[str, object]],
    expected_item_id: str,
) -> None:
    """Mỗi lỗi schema hoặc mức bank trên concept sinh error có item_id tương ứng."""
    concept_path = _write_json(
        tmp_path / "concept_questions.json",
        {"schema_version": 1, "questions": questions},
    )
    patterns_path = _write_json(
        tmp_path / "project_probing_patterns.json",
        {"schema_version": 1, "patterns": _valid_four_patterns()},
    )

    report = validate_bank_files(concept_path, patterns_path, ocr_dir=None)
    errors = [issue for issue in report.issues if issue.level == "error"]

    assert report.has_errors is True
    assert len(errors) >= 1
    assert any(err.item_id == expected_item_id for err in errors)


def test_validate_bank_files_reports_duplicate_ids_and_normalized_duplicate_questions(
    tmp_path: Path,
) -> None:
    """Phát hiện trùng id và phát hiện hai câu hỏi chỉ khác hoa thường/khoảng trắng."""
    patterns_path = _write_json(
        tmp_path / "project_probing_patterns.json",
        {"schema_version": 1, "patterns": _valid_four_patterns()},
    )

    dup_id_path = _write_json(
        tmp_path / "dup_id.json",
        {
            "schema_version": 1,
            "questions": [
                _make_concept_item("same_id", question="Câu hỏi thứ nhất khác nội dung?"),
                _make_concept_item("same_id", question="Câu hỏi thứ hai khác nội dung?"),
            ],
        },
    )
    dup_id_report = validate_bank_files(dup_id_path, patterns_path, ocr_dir=None)
    assert dup_id_report.has_errors is True

    dup_text_path = _write_json(
        tmp_path / "dup_text.json",
        {
            "schema_version": 1,
            "questions": [
                _make_concept_item("q_a", question="What is Overfitting in ML?"),
                _make_concept_item("q_b", question="  what   is overfitting   in ml? "),
            ],
        },
    )
    dup_text_report = validate_bank_files(dup_text_path, patterns_path, ocr_dir=None)
    assert dup_text_report.has_errors is True


def test_validate_bank_files_collects_multiple_record_errors_without_early_stop(
    tmp_path: Path,
) -> None:
    """Hai bản ghi lỗi trong cùng một file đều được gom báo cáo đầy đủ, không dừng sớm."""
    concept_path = _write_json(
        tmp_path / "concept_questions.json",
        {
            "schema_version": 1,
            "questions": [
                _make_concept_item("err_one", topic="InvalidTopic"),
                _make_concept_item(
                    "err_two",
                    must_have_keys=[{"key": "Tổng điểm bị thiếu.", "points": 4.0}],
                ),
            ],
        },
    )
    patterns_path = _write_json(
        tmp_path / "project_probing_patterns.json",
        {"schema_version": 1, "patterns": _valid_four_patterns()},
    )

    report = validate_bank_files(concept_path, patterns_path, ocr_dir=None)
    error_ids = {issue.item_id for issue in report.issues if issue.level == "error"}

    assert "err_one" in error_ids
    assert "err_two" in error_ids


@pytest.mark.parametrize(
    ("mutated_pattern", "expected_id"),
    [
        # Template chứa nguyên văn một key của concept
        (
            _make_pattern_item(
                "leak_key_pat",
                "data_leakage",
                templates=[
                    {
                        "lang": "vi",
                        "text": (
                            "Bạn có giải thích đúng bản chất phân tách tập train và test không?"
                        ),
                    },
                    {"lang": "en", "text": "How did you verify split integrity in your pipeline?"},
                ],
            ),
            "leak_key_pat",
        ),
        # Chứa từ cấm 'đáp án'
        (
            _make_pattern_item(
                "banned_word_pat",
                "model_baseline",
                intent="Kiểm tra xem ứng viên có nêu đúng đáp án mong đợi không.",
            ),
            "banned_word_pat",
        ),
        # Chứa trường lạ (extra='forbid')
        (
            _make_pattern_item(
                "extra_field_pat",
                "loss_metric",
                expected_answer="Không được phép xuất hiện trong pattern công khai.",
            ),
            "extra_field_pat",
        ),
    ],
)
def test_validate_bank_files_blocks_pattern_rubric_leakage_and_extra_fields(
    tmp_path: Path,
    mutated_pattern: dict[str, object],
    expected_id: str,
) -> None:
    """Chặn rò rỉ rubric ở pattern: trùng key/trap, chứa từ cấm hoặc chứa trường lạ."""
    concept_path = _write_json(
        tmp_path / "concept_questions.json",
        {"schema_version": 1, "questions": [_make_concept_item("ml_q1")]},
    )
    patterns = [p for p in _valid_four_patterns() if p["category"] != mutated_pattern["category"]]
    patterns.append(mutated_pattern)
    patterns_path = _write_json(
        tmp_path / "project_probing_patterns.json",
        {"schema_version": 1, "patterns": patterns},
    )

    report = validate_bank_files(concept_path, patterns_path, ocr_dir=None)
    errors = [issue for issue in report.issues if issue.level == "error"]

    assert report.has_errors is True
    assert any(err.item_id == expected_id for err in errors)


def test_validate_bank_files_warns_on_copyright_verbatim_copy_and_key_trap_overlap(
    tmp_path: Path,
) -> None:
    """Cảnh báo bản quyền khi key chép nguyên văn >= 80 ký tự và cảnh báo trap gần trùng key."""
    long_source_sentence = (
        "Gradient clipping prevents exploding gradients during backpropagation through long "
        "recurrent sequences by rescaling the gradient vector norm to a fixed threshold value."
    )
    assert len(long_source_sentence) >= 120

    ocr_dir = tmp_path / "ocr_markdown"
    source_page = ocr_dir / "ai_engineer_notes" / "page_01.md"
    source_page.parent.mkdir(parents=True, exist_ok=True)
    source_page.write_text(
        (
            "<!-- source_pdf: AI_Engineer_Interview_Notes.pdf | "
            "source_image: images/page_01_1.jpg | page: 1 -->\n"
            "### Q?: Why do we use gradient clipping?\n"
            f"{long_source_sentence}\n"
        ),
        encoding="utf-8",
    )

    concept_path = _write_json(
        tmp_path / "concept_questions.json",
        {
            "schema_version": 1,
            "questions": [
                _make_concept_item(
                    "copyright_and_overlap",
                    must_have_keys=[
                        {"key": long_source_sentence, "points": 5.0},
                        {
                            "key": "Chuẩn hóa vector gradient khi vượt ngưỡng cho phép.",
                            "points": 5.0,
                        },
                    ],
                    red_flags=[
                        {
                            "trap": "Chuẩn hóa vector gradient khi vượt ngưỡng cho phép!",
                            "penalty": 2.0,
                            "critical": False,
                        }
                    ],
                    source={
                        "file": "AI_Engineer_Interview_Notes.pdf",
                        "page": 1,
                        "question_label": "Q?",
                    },
                )
            ],
        },
    )
    patterns_path = _write_json(
        tmp_path / "project_probing_patterns.json",
        {"schema_version": 1, "patterns": _valid_four_patterns()},
    )

    report = validate_bank_files(concept_path, patterns_path, ocr_dir=ocr_dir)
    warnings = [issue for issue in report.issues if issue.level == "warning"]

    assert report.has_errors is False
    # Ít nhất 2 warning: 1 bản quyền (>= 80 ký tự trùng) và 1 trap gần trùng key
    assert len(warnings) >= 2


def test_load_bank_helpers_raise_bank_validation_error_on_invalid_json(tmp_path: Path) -> None:
    """load_concept_bank và load_probing_bank ném BankValidationError khi JSON hoặc schema lỗi."""
    bad_concepts = tmp_path / "bad_concepts.json"
    bad_concepts.write_text("{not valid json", encoding="utf-8")

    bad_patterns = _write_json(
        tmp_path / "bad_patterns.json",
        {"schema_version": 1, "patterns": [{"id": "broken"}]},
    )

    with pytest.raises(BankValidationError):
        load_concept_bank(bad_concepts)

    with pytest.raises(BankValidationError):
        load_probing_bank(bad_patterns)


@pytest.mark.parametrize(
    "banned_phrase",
    [
        "must_have_keys",
        "red_flags",
        "red-flag",
        "common_misconceptions_traps",
        unicodedata.normalize("NFD", "đáp án"),
        "core_technical_truth",
        "truth",
    ],
)
def test_validate_bank_files_blocks_banned_terms_with_separators_nfd_and_truth(
    tmp_path: Path,
    banned_phrase: str,
) -> None:
    """Mục 1: bắt từ cấm có '_', '-', tiếng Việt dạng NFD và core_technical_truth/truth."""
    concept_path = _write_json(
        tmp_path / "concept_questions.json",
        {"schema_version": 1, "questions": [_make_concept_item("ml_q1")]},
    )
    mutated = _make_pattern_item(
        "banned_variant_pat",
        "model_baseline",
        intent=f"Kiểm tra cách trình bày {banned_phrase} trong dự án.",
    )
    patterns = [p for p in _valid_four_patterns() if p["category"] != "model_baseline"]
    patterns.append(mutated)
    patterns_path = _write_json(
        tmp_path / "project_probing_patterns.json",
        {"schema_version": 1, "patterns": patterns},
    )

    report = validate_bank_files(concept_path, patterns_path, ocr_dir=None)
    errors = [issue for issue in report.issues if issue.level == "error"]

    assert report.has_errors is True
    assert any(err.item_id == "banned_variant_pat" and "từ cấm" in err.message for err in errors)


def test_validate_bank_files_leaks_longest_match_autojunk_and_short_rubric(
    tmp_path: Path,
) -> None:
    """Mục 2: bắt đoạn trùng >= 30 ký tự chiều ngược (autojunk=False), rubric ngắn >= 2 từ."""
    shared_phrase = "fit feature scaler only on training fold before transform"
    long_truth = (
        "pipeline design principle for evaluation integrity " * 4
        + shared_phrase
        + " in model validation"
    )
    assert len(long_truth) >= 200

    concept_path = _write_json(
        tmp_path / "concept_questions.json",
        {
            "schema_version": 1,
            "questions": [
                _make_concept_item(
                    "leak_check_q",
                    core_technical_truth=long_truth,
                    must_have_keys=[
                        {"key": "fit train", "points": 5.0},
                        {"key": "softmax", "points": 5.0},
                    ],
                )
            ],
        },
    )

    # 1. Template ngắn chứa đoạn trùng >= 30 ký tự từ core_technical_truth dài >= 200 ký tự
    longest_match_pat = _make_pattern_item(
        "leak_longest_pat",
        "data_leakage",
        templates=[
            {"lang": "vi", "text": "Bạn xử lý chuẩn hóa đặc trưng trong pipeline như thế nào?"},
            {"lang": "en", "text": f"Why must we {shared_phrase}?"},
        ],
    )
    # 2. Rubric ngắn (< 12 ký tự, >= 2 từ) khớp đúng biên từ -> phải báo lỗi
    short_two_words_pat = _make_pattern_item(
        "leak_short_pat",
        "model_baseline",
        templates=[
            {"lang": "vi", "text": "Bạn chọn mô hình cơ sở theo tiêu chí nào ban đầu?"},
            {"lang": "en", "text": "When should you fit train steps in your workflow?"},
        ],
    )
    # 3. Chuỗi rubric ngắn nằm giữa từ khác (không đúng biên từ) -> không báo lỗi
    boundary_safe_pat = _make_pattern_item(
        "safe_boundary_pat",
        "loss_metric",
        templates=[
            {"lang": "vi", "text": "Bạn thiết kế hàm mất mát cho bài toán phân loại ra sao?"},
            {"lang": "en", "text": "How did you outfit training workflows for reproducibility?"},
        ],
    )
    # 4. Rubric ngắn 1 từ ('softmax') -> không báo nhầm rò rỉ
    one_word_safe_pat = _make_pattern_item(
        "safe_one_word_pat",
        "failure_practicality",
        templates=[
            {"lang": "vi", "text": "Bạn theo dõi độ ổn định mô hình sau triển khai thế nào?"},
            {"lang": "en", "text": "How did you calibrate softmax temperature during serving?"},
        ],
    )

    patterns_path = _write_json(
        tmp_path / "project_probing_patterns.json",
        {
            "schema_version": 1,
            "patterns": [
                longest_match_pat,
                short_two_words_pat,
                boundary_safe_pat,
                one_word_safe_pat,
            ],
        },
    )

    report = validate_bank_files(concept_path, patterns_path, ocr_dir=None)
    error_ids = {issue.item_id for issue in report.issues if issue.level == "error"}

    assert "leak_longest_pat" in error_ids
    assert "leak_short_pat" in error_ids
    assert "safe_boundary_pat" not in error_ids
    assert "safe_one_word_pat" not in error_ids


def test_validate_bank_files_detects_long_key_trap_overlap_with_autojunk_disabled(
    tmp_path: Path,
) -> None:
    """Mục 2: trap gần trùng key dài >= 200 ký tự vẫn bị cảnh báo nhờ autojunk=False."""
    base_text = ("prevent target leakage across temporal validation splits " * 4).strip()
    assert len(base_text) >= 200

    concept_path = _write_json(
        tmp_path / "concept_questions.json",
        {
            "schema_version": 1,
            "questions": [
                _make_concept_item(
                    "long_overlap_q",
                    must_have_keys=[
                        {"key": f"{base_text} always", "points": 5.0},
                        {"key": "Đánh giá trên tập giữ lại theo mốc thời gian.", "points": 5.0},
                    ],
                    red_flags=[
                        {
                            "trap": f"{base_text} never",
                            "penalty": 2.0,
                            "critical": False,
                        }
                    ],
                )
            ],
        },
    )
    patterns_path = _write_json(
        tmp_path / "project_probing_patterns.json",
        {"schema_version": 1, "patterns": _valid_four_patterns()},
    )

    report = validate_bank_files(concept_path, patterns_path, ocr_dir=None)
    warnings = [issue for issue in report.issues if issue.level == "warning"]

    assert report.has_errors is False
    assert any(w.item_id == "long_overlap_q" and "mâu thuẫn" in w.message for w in warnings)


def test_validate_bank_files_warns_copyright_on_core_technical_truth(tmp_path: Path) -> None:
    """Mục 11: cảnh báo bản quyền khi core_technical_truth chép nguyên văn >= 80 ký tự từ OCR."""
    verbatim_sentence = (
        "Layer normalization computes mean and variance across all hidden features of each "
        "individual training example independently of the mini batch size."
    )
    assert len(verbatim_sentence) >= 100

    ocr_dir = tmp_path / "ocr_markdown"
    page_path = ocr_dir / "ai_engineer_notes" / "page_01.md"
    page_path.parent.mkdir(parents=True, exist_ok=True)
    page_path.write_text(
        (
            "<!-- source_pdf: AI_Engineer_Interview_Notes.pdf | "
            "source_image: images/page_01_1.jpg | page: 1 -->\n"
            "### Q?: How does LayerNorm work?\n"
            f"{verbatim_sentence}\n"
        ),
        encoding="utf-8",
    )

    concept_path = _write_json(
        tmp_path / "concept_questions.json",
        {
            "schema_version": 1,
            "questions": [
                _make_concept_item(
                    "truth_copy_q",
                    question="Sự khác biệt giữa chuẩn hóa theo lớp và theo lô là gì?",
                    core_technical_truth=verbatim_sentence,
                    source={
                        "file": "AI_Engineer_Interview_Notes.pdf",
                        "page": 1,
                        "question_label": "Q?",
                    },
                )
            ],
        },
    )
    patterns_path = _write_json(
        tmp_path / "project_probing_patterns.json",
        {"schema_version": 1, "patterns": _valid_four_patterns()},
    )

    report = validate_bank_files(concept_path, patterns_path, ocr_dir=ocr_dir)
    warnings = [issue for issue in report.issues if issue.level == "warning"]

    assert report.has_errors is False
    assert any(
        w.item_id == "truth_copy_q" and "core_technical_truth" in w.message for w in warnings
    )


def test_validate_bank_files_rejects_boolean_schema_version(tmp_path: Path) -> None:
    """Mục 15: schema_version kiểu bool (true) bị báo lỗi, không chấp nhận như số nguyên 1."""
    concept_path = _write_json(
        tmp_path / "concept_questions.json",
        {"schema_version": True, "questions": [_make_concept_item("ml_q1")]},
    )
    patterns_path = _write_json(
        tmp_path / "project_probing_patterns.json",
        {"schema_version": True, "patterns": _valid_four_patterns()},
    )

    report = validate_bank_files(concept_path, patterns_path, ocr_dir=None)
    errors = [issue for issue in report.issues if issue.level == "error"]

    assert report.has_errors is True
    assert any(
        err.file == "concept_questions.json" and "schema_version" in err.message for err in errors
    )
    assert any(
        err.file == "project_probing_patterns.json" and "schema_version" in err.message
        for err in errors
    )


def test_validate_bank_files_skips_bank_level_warnings_when_file_unreadable(
    tmp_path: Path,
) -> None:
    """Mục 17: file JSON hỏng chỉ báo lỗi đọc/parse, không sinh cảnh báo mức bank giả."""
    concept_path = tmp_path / "concept_questions.json"
    concept_path.write_text("{broken json", encoding="utf-8")
    patterns_path = tmp_path / "project_probing_patterns.json"
    patterns_path.write_text("{also broken", encoding="utf-8")

    report = validate_bank_files(concept_path, patterns_path, ocr_dir=None)
    errors = [issue for issue in report.issues if issue.level == "error"]
    warnings = [issue for issue in report.issues if issue.level == "warning"]

    assert report.has_errors is True
    assert len(errors) == 2
    assert warnings == []
