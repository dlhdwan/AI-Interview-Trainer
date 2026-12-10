"""Unit tests cho bộ trích xuất văn bản CV từ PDF trong RAM (`src.intake.cv_parser`)."""

import builtins
import tempfile

import pymupdf
import pytest

from src.core.errors import CvInputError, CvNoTextLayerError, InputValidationError
from src.intake.cv_parser import extract_cv_text


def _make_text_pdf(pages: list[str], *, user_pw: str | None = None) -> bytes:
    """Dựng PDF giả hoàn toàn trong bộ nhớ với nội dung văn bản cho từng trang."""
    with pymupdf.open() as doc:
        for page_text in pages:
            page = doc.new_page()
            if page_text:
                page.insert_text((72, 72), page_text)
        if user_pw is not None:
            return doc.tobytes(
                encryption=pymupdf.PDF_ENCRYPT_AES_256,
                owner_pw="owner-test-pw",
                user_pw=user_pw,
            )
        return doc.tobytes()


def _make_image_only_pdf() -> bytes:
    """Dựng PDF chỉ chứa một ảnh pixmap (không có lớp văn bản)."""
    pix = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, 100, 100), False)
    pix.clear_with(200)
    with pymupdf.open() as doc:
        page = doc.new_page()
        page.insert_image(page.rect, pixmap=pix)
        return doc.tobytes()


def test_extract_cv_text_two_pages_preserves_order() -> None:
    """PDF nhiều trang có lớp văn bản giữ nguyên thứ tự nội dung các trang."""
    page1 = (
        "Page One Marker: Built a retrieval augmented generation service with PyTorch "
        "and FastAPI for internal technical documentation search across engineering teams."
    )
    page2 = (
        "Page Two Marker: Trained classification pipelines with scikit-learn and Docker "
        "containers, achieving reproducible evaluation on curated benchmark splits."
    )
    pdf_bytes = _make_text_pdf([page1, page2])

    extracted = extract_cv_text(
        pdf_bytes,
        max_bytes=1_000_000,
        max_pages=10,
        max_chars=20_000,
        min_text_chars=100,
    )

    assert "Page One Marker" in extracted
    assert "Page Two Marker" in extracted
    assert extracted.index("Page One Marker") < extracted.index("Page Two Marker")


def test_extract_cv_text_blank_page_raises_cv_no_text_layer() -> None:
    """PDF chỉ gồm trang trắng báo lỗi CvNoTextLayerError (HTTP 422)."""
    blank_pdf = _make_text_pdf([""])

    with pytest.raises(CvNoTextLayerError) as exc_info:
        extract_cv_text(
            blank_pdf,
            max_bytes=1_000_000,
            max_pages=10,
            max_chars=20_000,
            min_text_chars=100,
        )

    assert isinstance(exc_info.value, InputValidationError)
    assert exc_info.value.code == "cv_no_text_layer"
    assert exc_info.value.http_status == 422


def test_extract_cv_text_image_only_pdf_raises_cv_no_text_layer() -> None:
    """PDF chỉ chứa ảnh (scan) báo lỗi CvNoTextLayerError."""
    image_pdf = _make_image_only_pdf()

    with pytest.raises(CvNoTextLayerError) as exc_info:
        extract_cv_text(
            image_pdf,
            max_bytes=1_000_000,
            max_pages=10,
            max_chars=20_000,
            min_text_chars=100,
        )

    assert exc_info.value.code == "cv_no_text_layer"


def test_extract_cv_text_too_little_text_raises_cv_no_text_layer() -> None:
    """PDF có số ký tự không trắng dưới ngưỡng min_text_chars bị coi là PDF scan."""
    sparse_pdf = _make_text_pdf(["Short text only"])

    with pytest.raises(CvNoTextLayerError) as exc_info:
        extract_cv_text(
            sparse_pdf,
            max_bytes=1_000_000,
            max_pages=10,
            max_chars=20_000,
            min_text_chars=100,
        )

    assert exc_info.value.code == "cv_no_text_layer"


def test_extract_cv_text_too_many_pages_raises() -> None:
    """PDF vượt quá max_pages báo lỗi InputValidationError với code cv_too_many_pages."""
    pages = [f"Page {idx}: AI ML Intern portfolio summary content." for idx in range(11)]
    pdf_bytes = _make_text_pdf(pages)

    with pytest.raises(InputValidationError) as exc_info:
        extract_cv_text(
            pdf_bytes,
            max_bytes=1_000_000,
            max_pages=10,
            max_chars=20_000,
            min_text_chars=50,
        )

    assert exc_info.value.code == "cv_too_many_pages"


def test_extract_cv_text_corrupted_pdf_raises_unreadable_without_cause() -> None:
    """Bytes có header %PDF- nhưng cấu trúc hỏng báo cv_unreadable và ẩn nguyên nhân gốc."""
    corrupted = b"%PDF-1.7\n%corrupted-binary-stream-without-valid-xref"

    with pytest.raises(InputValidationError) as exc_info:
        extract_cv_text(
            corrupted,
            max_bytes=1_000_000,
            max_pages=10,
            max_chars=20_000,
            min_text_chars=100,
        )

    assert exc_info.value.code == "cv_unreadable"
    assert exc_info.value.__cause__ is None


def test_extract_cv_text_encrypted_pdf_raises_cv_encrypted() -> None:
    """PDF đặt mật khẩu mở file báo lỗi InputValidationError với code cv_encrypted."""
    encrypted_pdf = _make_text_pdf(
        ["Encrypted CV text with enough characters to exceed the threshold easily."],
        user_pw="secret-open-pw",
    )

    with pytest.raises(InputValidationError) as exc_info:
        extract_cv_text(
            encrypted_pdf,
            max_bytes=1_000_000,
            max_pages=10,
            max_chars=20_000,
            min_text_chars=20,
        )

    assert exc_info.value.code == "cv_encrypted"


def test_extract_cv_text_rejects_invalid_upload() -> None:
    """Dữ liệu rỗng, quá dung lượng hoặc sai định dạng trả đúng mã cv_* và HTTP 422."""
    valid_pdf = _make_text_pdf(["Valid PDF body for size limit check." * 4])
    for bad_bytes, limit, expected_code in (
        (b"", 1_000_000, "cv_empty"),
        (b"GIF89a...", 1_000_000, "cv_unsupported_format"),
        (valid_pdf, 32, "cv_too_large"),
    ):
        with pytest.raises(CvInputError) as exc_info:
            extract_cv_text(
                bad_bytes,
                max_bytes=limit,
                max_pages=10,
                max_chars=20_000,
                min_text_chars=20,
            )
        assert exc_info.value.code == expected_code
        assert exc_info.value.http_status == 422


def test_extract_cv_text_truncates_at_whitespace_boundary() -> None:
    """Cắt về max_chars tại ranh giới khoảng trắng để không cắt đôi email/SĐT."""
    prefix = "Word " * 25
    text_with_boundary_email = f"{prefix}longname.canary@example.com " + ("tail " * 20)
    pdf_bytes = _make_text_pdf([text_with_boundary_email])

    extracted = extract_cv_text(
        pdf_bytes,
        max_bytes=1_000_000,
        max_pages=10,
        max_chars=140,
        min_text_chars=50,
    )

    assert len(extracted) <= 140
    assert "longname" not in extracted
    assert "example.com" not in extracted


def test_extract_cv_text_never_writes_to_disk(monkeypatch: pytest.MonkeyPatch) -> None:
    """Quá trình trích xuất CV chỉ xử lý trong RAM, không mở hay tạo file trên đĩa."""
    pdf_bytes = _make_text_pdf(
        [
            "In-memory CV processing test with PyTorch, RAG, FastAPI, Docker, and PostgreSQL "
            "experience for AI Engineer Intern position."
        ]
    )

    def _forbid_disk(*args: object, **kwargs: object) -> None:
        raise AssertionError("Không được phép ghi hoặc mở file trên đĩa khi đọc CV.")

    monkeypatch.setattr(builtins, "open", _forbid_disk)
    monkeypatch.setattr(tempfile, "NamedTemporaryFile", _forbid_disk)
    monkeypatch.setattr(tempfile, "mkstemp", _forbid_disk)

    extracted = extract_cv_text(
        pdf_bytes,
        max_bytes=1_000_000,
        max_pages=10,
        max_chars=20_000,
        min_text_chars=50,
    )

    assert "PyTorch" in extracted
