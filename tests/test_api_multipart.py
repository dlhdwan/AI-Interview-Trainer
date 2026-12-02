"""Kiểm thử bộ tách multipart/form-data hoàn toàn trong RAM của API."""

from __future__ import annotations

import tempfile

import pytest

from src.api.multipart import ParsedForm, parse_multipart
from src.core.errors import InputValidationError, PayloadTooLargeError

_BOUNDARY = "----test-boundary-01"
_ALLOWED_TEXT_FIELDS = frozenset({"jd", "project_pitch", "skills", "technical_language", "consent"})


def _build_multipart(
    parts: list[tuple[str, bytes, str | None, str | None]],
    *,
    boundary: str = _BOUNDARY,
) -> bytes:
    """Dựng payload multipart/form-data giả lập từ danh sách (name, data, filename, ctype)."""
    chunks: list[bytes] = []
    for name, data, filename, content_type in parts:
        chunks.append(f"--{boundary}\r\n".encode("ascii"))
        disp = f'Content-Disposition: form-data; name="{name}"'
        if filename is not None:
            disp += f'; filename="{filename}"'
        chunks.append(f"{disp}\r\n".encode())
        if content_type is not None:
            chunks.append(f"Content-Type: {content_type}\r\n".encode("ascii"))
        chunks.append(b"\r\n")
        chunks.append(data)
        chunks.append(b"\r\n")
    chunks.append(f"--{boundary}--\r\n".encode("ascii"))
    return b"".join(chunks)


def test_parse_multipart_valid_form_with_pdf() -> None:
    """Form hợp lệ kèm file PDF giả phải tách đúng các trường text và bytes CV."""
    pdf_bytes = b"%PDF-1.4\n1 0 obj\n<<>>\nendobj\n"
    body = _build_multipart(
        [
            ("jd", "Yêu cầu tuyển dụng thực tập sinh AI/ML".encode(), None, None),
            ("project_pitch", "Dự án RAG đánh giá tài liệu".encode(), None, None),
            ("skills", b"PyTorch, FastAPI", None, None),
            ("technical_language", b"vi", None, None),
            ("consent", b"true", None, None),
            ("cv", pdf_bytes, "cv_sample.pdf", "application/pdf"),
        ]
    )
    parsed = parse_multipart(
        body,
        f"multipart/form-data; boundary={_BOUNDARY}",
        text_fields=_ALLOWED_TEXT_FIELDS,
        file_field="cv",
        max_field_bytes=16_384,
        max_file_bytes=1024 * 1024,
    )

    assert isinstance(parsed, ParsedForm)
    assert parsed.fields == {
        "jd": "Yêu cầu tuyển dụng thực tập sinh AI/ML",
        "project_pitch": "Dự án RAG đánh giá tài liệu",
        "skills": "PyTorch, FastAPI",
        "technical_language": "vi",
        "consent": "true",
    }
    assert parsed.file == pdf_bytes
    assert parsed.file_content_type == "application/pdf"


def test_parse_multipart_valid_without_file() -> None:
    """Khi không gửi file đính kèm thì file và file_content_type đều là None."""
    body = _build_multipart(
        [
            ("jd", b"Job description sample text", None, None),
            ("project_pitch", b"Project pitch sample text", None, None),
            ("consent", b"true", None, None),
        ]
    )
    parsed = parse_multipart(
        body,
        f"multipart/form-data; boundary={_BOUNDARY}",
        text_fields=_ALLOWED_TEXT_FIELDS,
        file_field="cv",
        max_field_bytes=4096,
        max_file_bytes=4096,
    )

    assert parsed.fields["consent"] == "true"
    assert parsed.file is None
    assert parsed.file_content_type is None


def test_parse_multipart_rejects_unknown_field() -> None:
    """Trường lạ không nằm trong text_fields/file_field phải bị từ chối với multipart_invalid."""
    body = _build_multipart(
        [
            ("jd", b"Valid JD text", None, None),
            ("unknown_extra", b"unexpected", None, None),
        ]
    )
    with pytest.raises(InputValidationError) as exc_info:
        parse_multipart(
            body,
            f"multipart/form-data; boundary={_BOUNDARY}",
            text_fields=_ALLOWED_TEXT_FIELDS,
            file_field="cv",
            max_field_bytes=4096,
            max_file_bytes=4096,
        )
    assert exc_info.value.code == "multipart_invalid"


def test_parse_multipart_rejects_duplicate_text_and_file_fields() -> None:
    """Trùng tên trường text hoặc trùng file field đều phải raise InputValidationError."""
    dup_text_body = _build_multipart(
        [
            ("jd", b"First JD", None, None),
            ("jd", b"Second JD", None, None),
        ]
    )
    with pytest.raises(InputValidationError) as exc_text:
        parse_multipart(
            dup_text_body,
            f"multipart/form-data; boundary={_BOUNDARY}",
            text_fields=_ALLOWED_TEXT_FIELDS,
            file_field="cv",
            max_field_bytes=4096,
            max_file_bytes=4096,
        )
    assert exc_text.value.code == "multipart_invalid"

    dup_file_body = _build_multipart(
        [
            ("jd", b"Valid JD", None, None),
            ("cv", b"%PDF-1.4\nA", "a.pdf", "application/pdf"),
            ("cv", b"%PDF-1.4\nB", "b.pdf", "application/pdf"),
        ]
    )
    with pytest.raises(InputValidationError) as exc_file:
        parse_multipart(
            dup_file_body,
            f"multipart/form-data; boundary={_BOUNDARY}",
            text_fields=_ALLOWED_TEXT_FIELDS,
            file_field="cv",
            max_field_bytes=4096,
            max_file_bytes=4096,
        )
    assert exc_file.value.code == "multipart_invalid"


def test_parse_multipart_rejects_too_many_parts() -> None:
    """Số phần vượt quá max_parts phải raise InputValidationError mã multipart_invalid."""
    body = _build_multipart(
        [
            ("jd", b"a", None, None),
            ("project_pitch", b"b", None, None),
            ("skills", b"c", None, None),
            ("consent", b"true", None, None),
        ]
    )
    with pytest.raises(InputValidationError) as exc_info:
        parse_multipart(
            body,
            f"multipart/form-data; boundary={_BOUNDARY}",
            text_fields=_ALLOWED_TEXT_FIELDS,
            file_field="cv",
            max_field_bytes=4096,
            max_file_bytes=4096,
            max_parts=3,
        )
    assert exc_info.value.code == "multipart_invalid"


def test_parse_multipart_rejects_oversized_file_and_field() -> None:
    """File vượt max_file_bytes hoặc field vượt max_field_bytes: PayloadTooLargeError."""
    oversized_file = _build_multipart(
        [
            ("jd", b"Valid JD", None, None),
            ("cv", b"%PDF-" + (b"0" * 200), "big.pdf", "application/pdf"),
        ]
    )
    with pytest.raises(PayloadTooLargeError):
        parse_multipart(
            oversized_file,
            f"multipart/form-data; boundary={_BOUNDARY}",
            text_fields=_ALLOWED_TEXT_FIELDS,
            file_field="cv",
            max_field_bytes=4096,
            max_file_bytes=100,
        )

    oversized_field = _build_multipart(
        [
            ("jd", b"x" * 120, None, None),
        ]
    )
    with pytest.raises(PayloadTooLargeError):
        parse_multipart(
            oversized_field,
            f"multipart/form-data; boundary={_BOUNDARY}",
            text_fields=_ALLOWED_TEXT_FIELDS,
            file_field="cv",
            max_field_bytes=64,
            max_file_bytes=4096,
        )


@pytest.mark.parametrize(
    ("content_type", "body"),
    [
        ("application/json", b'{"jd": "x"}'),
        ("multipart/form-data", b"--abc\r\n"),
        (f"multipart/form-data; boundary={_BOUNDARY}", b"not-a-valid-multipart-payload"),
    ],
)
def test_parse_multipart_rejects_invalid_boundary_and_content_type(
    content_type: str,
    body: bytes,
) -> None:
    """Content-Type sai, thiếu boundary hoặc body hỏng phải raise InputValidationError."""
    with pytest.raises(InputValidationError) as exc_info:
        parse_multipart(
            body,
            content_type,
            text_fields=_ALLOWED_TEXT_FIELDS,
            file_field="cv",
            max_field_bytes=4096,
            max_file_bytes=4096,
        )
    assert exc_info.value.code == "multipart_invalid"


def test_parse_multipart_rejects_invalid_utf8_field() -> None:
    """Field văn bản không giải mã được UTF-8 phải raise InputValidationError."""
    body = _build_multipart(
        [
            ("jd", b"\xff\xfe\xfd", None, None),
        ]
    )
    with pytest.raises(InputValidationError) as exc_info:
        parse_multipart(
            body,
            f"multipart/form-data; boundary={_BOUNDARY}",
            text_fields=_ALLOWED_TEXT_FIELDS,
            file_field="cv",
            max_field_bytes=4096,
            max_file_bytes=4096,
        )
    assert exc_info.value.code == "multipart_invalid"


def test_parse_multipart_never_creates_temp_files(monkeypatch: pytest.MonkeyPatch) -> None:
    """Cấm toàn bộ hàm tạo file tạm của tempfile; parse multipart vẫn chạy thuần trong RAM."""

    def _forbid_temp(*args: object, **kwargs: object) -> object:
        raise AssertionError("Không được tạo file tạm khi parse multipart.")

    monkeypatch.setattr(tempfile, "SpooledTemporaryFile", _forbid_temp)
    monkeypatch.setattr(tempfile, "NamedTemporaryFile", _forbid_temp)
    monkeypatch.setattr(tempfile, "TemporaryFile", _forbid_temp)

    pdf_bytes = b"%PDF-1.4\n" + (b"A" * 512)
    body = _build_multipart(
        [
            ("jd", b"Sample JD content", None, None),
            ("consent", b"true", None, None),
            ("cv", pdf_bytes, "resume.pdf", "application/pdf"),
        ]
    )
    parsed = parse_multipart(
        body,
        f"multipart/form-data; boundary={_BOUNDARY}",
        text_fields=_ALLOWED_TEXT_FIELDS,
        file_field="cv",
        max_field_bytes=4096,
        max_file_bytes=4096,
    )

    assert parsed.file == pdf_bytes
    assert parsed.fields["consent"] == "true"
