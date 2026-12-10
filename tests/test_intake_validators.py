"""Unit tests cho chuẩn hóa và kiểm tra dữ liệu đầu vào (`src.intake.validators`)."""

import unicodedata

import pytest

from src.core.errors import CvInputError, InputValidationError
from src.intake.validators import (
    check_answer,
    check_cv_upload,
    check_text_field,
    normalize_text,
    parse_skills,
)


def test_normalize_text_strips_zero_width_normalizes_newlines_nfc_and_control_chars() -> None:
    """Chuẩn hóa NFC, thống nhất xuống dòng, bỏ ký tự ẩn và giữ tab/newline."""
    assert normalize_text("a\u200bb") == "ab"
    assert normalize_text("x\r\ny\rz") == "x\ny\nz"

    nfd_name = unicodedata.normalize("NFD", "Nguyễn")
    assert nfd_name != "Nguyễn"
    assert normalize_text(nfd_name) == "Nguyễn"

    messy = "  \ufeff\u200cXin\u200d chào\x07\x00\tPython\u2060\nDòng 2  "
    assert normalize_text(messy) == "Xin chào\tPython\nDòng 2"


def test_check_text_field_enforces_min_max_and_optional() -> None:
    """Kiểm tra biên độ dài tối thiểu, tối đa và trường tùy chọn (min_chars=0)."""
    for invalid in (None, "", "   \n\t  ", "a" * 49):
        with pytest.raises(InputValidationError):
            check_text_field("jd", invalid, min_chars=50, max_chars=10_000)

    assert check_text_field("jd", "a" * 50, min_chars=50, max_chars=10_000) == "a" * 50
    assert check_text_field("jd", "b" * 10_000, min_chars=50, max_chars=10_000) == "b" * 10_000

    with pytest.raises(InputValidationError):
        check_text_field("jd", "c" * 10_001, min_chars=50, max_chars=10_000)

    assert check_text_field("jd", None, min_chars=0, max_chars=1_000) == ""
    assert check_text_field("jd", "  ", min_chars=0, max_chars=1_000) == ""


def test_check_text_field_error_hides_input_content() -> None:
    """Thông điệp lỗi chỉ nêu tên ô và giới hạn, không làm lộ nội dung đầu vào."""
    short_canary = "CANARY_JD_123"
    with pytest.raises(InputValidationError) as short_exc:
        check_text_field("jd", short_canary, min_chars=50, max_chars=10_000)
    assert short_canary not in str(short_exc.value)

    long_canary = "CANARY_JD_LONG_999 " + ("x" * 10_000)
    with pytest.raises(InputValidationError) as long_exc:
        check_text_field("jd", long_canary, min_chars=50, max_chars=10_000)
    assert "CANARY_JD_LONG_999" not in str(long_exc.value)


def test_parse_skills_splits_deduplicates_casefold_and_preserves_order() -> None:
    """Tách đa dấu phân cách, bỏ rỗng và khử trùng không phân biệt hoa thường."""
    raw = "PyTorch, LoRA;RAG\n• Docker, , pytorch | ; FastAPI\n"
    assert parse_skills(raw, max_total_chars=1_000) == [
        "PyTorch",
        "LoRA",
        "RAG",
        "Docker",
        "FastAPI",
    ]


def test_parse_skills_empty_or_none_returns_empty() -> None:
    """Đầu vào None, rỗng hoặc chỉ gồm dấu phân cách trả về danh sách rỗng."""
    assert parse_skills(None, max_total_chars=1_000) == []
    assert parse_skills("", max_total_chars=1_000) == []
    assert parse_skills(" , ; | • \n ", max_total_chars=1_000) == []


def test_parse_skills_rejects_too_many_long_item_and_total_overflow() -> None:
    """Từ chối khi quá 30 mục, mục quá 60 ký tự hoặc tổng ký tự vượt ngưỡng."""
    too_many = ", ".join(f"Skill{i}" for i in range(31))
    with pytest.raises(InputValidationError):
        parse_skills(too_many, max_total_chars=1_000)

    long_item = "CANARY_SKILL_OVERFLOW_" + ("x" * (61 - len("CANARY_SKILL_OVERFLOW_")))
    with pytest.raises(InputValidationError) as item_exc:
        parse_skills(f"PyTorch, {long_item}", max_total_chars=1_000)
    message = str(item_exc.value)
    assert "mục 2" in message.lower()
    assert "CANARY_SKILL_OVERFLOW" not in message

    overflow_items = ", ".join(f"TechStackName{i:02d}" for i in range(10))
    with pytest.raises(InputValidationError) as total_exc:
        parse_skills(overflow_items, max_total_chars=50)
    assert "TechStackName00" not in str(total_exc.value)


def test_check_cv_upload_validates_empty_and_max_bytes() -> None:
    """Kiểm tra bytes CV rỗng (cv_empty) và vượt giới hạn dung lượng (cv_too_large)."""
    with pytest.raises(CvInputError) as empty_exc:
        check_cv_upload(b"", max_bytes=128)
    assert empty_exc.value.code == "cv_empty"
    assert empty_exc.value.http_status == 422

    with pytest.raises(CvInputError) as large_exc:
        check_cv_upload(b"%PDF-1.7\n" + b"x" * 200, max_bytes=128)
    assert large_exc.value.code == "cv_too_large"
    assert large_exc.value.http_status == 422

    check_cv_upload(b"%PDF-1.7\n%valid-stub", max_bytes=128)


def test_check_answer_normalizes_and_enforces_max_chars() -> None:
    """Kiểm tra chuẩn hóa câu trả lời, từ chối rỗng và chặn vượt max_chars."""
    for empty_answer in ("", "   \n\t ", "\u200b\ufeff"):
        with pytest.raises(InputValidationError):
            check_answer(empty_answer, max_chars=4_000)

    assert check_answer("  Em dùng LoRA\r\nrank 8.  ", max_chars=4_000) == "Em dùng LoRA\nrank 8."
    assert check_answer("a" * 4_000, max_chars=4_000) == "a" * 4_000

    long_canary = "CANARY_ANSWER_4001_" + ("a" * (4_001 - len("CANARY_ANSWER_4001_")))
    with pytest.raises(InputValidationError) as exc_info:
        check_answer(long_canary, max_chars=4_000)
    assert "CANARY_ANSWER_4001" not in str(exc_info.value)
