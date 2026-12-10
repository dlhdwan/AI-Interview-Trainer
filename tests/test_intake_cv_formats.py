"""Unit tests cho đọc nhiều định dạng CV (DOCX, TEX, PDF) và phát hiện lỗi định dạng."""

import io
import re
import time
import zipfile
from collections.abc import Callable

import pymupdf
import pytest
from docx import Document

from src.core.errors import CvInputError, CvNoTextLayerError
from src.intake.cv_parser import extract_cv_text


def _make_docx_bytes() -> bytes:
    """Dựng file DOCX hợp lệ gồm đoạn văn và bảng hoàn toàn trong BytesIO."""
    doc = Document()
    doc.add_paragraph("SUMMARY: AI Engineer Intern experienced in PyTorch and RAG pipelines.")
    table = doc.add_table(rows=2, cols=2)
    table.cell(0, 0).text = "Skill"
    table.cell(0, 1).text = "Level"
    table.cell(1, 0).text = "FastAPI"
    table.cell(1, 1).text = "Production"
    doc.add_paragraph(
        "PROJECTS: Built retrieval augmented generation service with strict train/test split."
    )
    buf = io.BytesIO()
    doc.save(buf)
    return buf.getvalue()


def _patch_docx_document_xml(docx_bytes: bytes, replacer: Callable[[str], str]) -> bytes:
    """Chỉnh sửa `word/document.xml` bên trong file DOCX trong RAM bằng hàm thay thế."""
    out = io.BytesIO()
    with (
        zipfile.ZipFile(io.BytesIO(docx_bytes), "r") as src_zip,
        zipfile.ZipFile(out, "w", compression=zipfile.ZIP_DEFLATED) as dst_zip,
    ):
        for info in src_zip.infolist():
            content = src_zip.read(info.filename)
            if info.filename == "word/document.xml":
                content = replacer(content.decode("utf-8")).encode("utf-8")
            dst_zip.writestr(info.filename, content)
    return out.getvalue()


def _make_short_docx_bytes(text: str) -> bytes:
    """Dựng file DOCX ngắn chỉ chứa một đoạn văn bản."""
    doc = Document()
    doc.add_paragraph(text)
    buf = io.BytesIO()
    doc.save(buf)
    return buf.getvalue()


def _make_pdf_bytes(text: str) -> bytes:
    """Dựng PDF có lớp văn bản hoàn toàn trong bộ nhớ."""
    with pymupdf.open() as doc:
        page = doc.new_page()
        page.insert_text((72, 72), text)
        return doc.tobytes()


def _make_scan_pdf_bytes() -> bytes:
    """Dựng PDF chỉ có ảnh (không có lớp văn bản) để mô phỏng bản scan."""
    pix = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, 120, 120), False)
    pix.clear_with(215)
    with pymupdf.open() as doc:
        page = doc.new_page()
        page.insert_image(page.rect, pixmap=pix)
        return doc.tobytes()


def _make_zip_bytes(entries: dict[str, bytes]) -> bytes:
    """Dựng file zip nén từ ánh xạ tên entry -> nội dung bytes hoàn toàn trong BytesIO."""
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        for name, content in entries.items():
            archive.writestr(name, content)
    return buf.getvalue()


def _make_encrypted_flag_docx_zip() -> bytes:
    """Dựng file zip có `word/document.xml` nhưng bật cờ mã hóa (bit 0x1) trong header."""
    raw = bytearray(_make_zip_bytes({"word/document.xml": b"<w:document/>"}))
    cd_offset = raw.find(b"PK\x01\x02")
    assert cd_offset >= 0
    raw[cd_offset + 8] |= 0x01
    return bytes(raw)


def test_extract_cv_text_docx_paragraphs_and_tables_in_order() -> None:
    """Đọc DOCX (đoạn văn + bảng) trong BytesIO ra đúng chữ theo thứ tự tài liệu."""
    docx_bytes = _make_docx_bytes()

    text = extract_cv_text(
        docx_bytes,
        max_bytes=1_000_000,
        max_pages=10,
        max_chars=20_000,
        min_text_chars=50,
    )

    assert "SUMMARY: AI Engineer Intern" in text
    assert "Skill | Level" in text
    assert "FastAPI | Production" in text
    assert "PROJECTS: Built retrieval augmented generation" in text
    assert text.index("SUMMARY:") < text.index("FastAPI | Production") < text.index("PROJECTS:")


def test_extract_cv_text_tex_strips_preamble_comments_handles_href_and_macros() -> None:
    """Đọc TEX bỏ preamble, bỏ comment %, giữ \\%, đổi \\href{url}{chữ} và macro chuẩn."""
    tex_source = (
        "\ufeff"
        "\\documentclass[11pt]{article}\n"
        "\\usepackage{hyperref}\n"
        "\\newcommand{\\hiddenmacro}{PREAMBLE_SECRET_SHOULD_NOT_APPEAR}\n"
        "\\begin{document}\n"
        "% HIDDEN_COMMENT_SHOULD_NOT_APPEAR\n"
        "\\section*{Projects}\n"
        "Built \\textbf{RAG Pipeline} with 95\\% accuracy, see "
        "\\href{https://example.com/private-repo}{Project Demo Link} "
        "using PyTorch, FAISS, and FastAPI for internal document search.\n"
        "\\end{document}\n"
    ).encode("utf-8")

    text = extract_cv_text(
        tex_source,
        max_bytes=1_000_000,
        max_pages=10,
        max_chars=20_000,
        min_text_chars=50,
    )

    assert "PREAMBLE_SECRET_SHOULD_NOT_APPEAR" not in text
    assert "HIDDEN_COMMENT_SHOULD_NOT_APPEAR" not in text
    assert "https://example.com/private-repo" not in text
    assert "RAG Pipeline" in text
    assert "95%" in text
    assert "Project Demo Link" in text
    assert "PyTorch" in text


def test_extract_cv_text_pdf_with_text_layer() -> None:
    """Đọc PDF có lớp văn bản tạo trong RAM trả đúng nội dung chữ."""
    pdf_bytes = _make_pdf_bytes(
        "AI/ML Engineer Intern with hands-on PyTorch, RAG retrieval, FAISS, and FastAPI projects."
    )

    text = extract_cv_text(
        pdf_bytes,
        max_bytes=1_000_000,
        max_pages=10,
        max_chars=20_000,
        min_text_chars=50,
    )

    assert "PyTorch" in text
    assert "FastAPI" in text


def test_extract_cv_text_pdf_scan_raises_cv_no_text_layer() -> None:
    """PDF scan không có lớp văn bản báo CvNoTextLayerError với code='cv_no_text_layer'."""
    with pytest.raises(CvNoTextLayerError) as exc_info:
        extract_cv_text(
            _make_scan_pdf_bytes(),
            max_bytes=1_000_000,
            max_pages=10,
            max_chars=20_000,
            min_text_chars=50,
        )

    assert isinstance(exc_info.value, CvInputError)
    assert exc_info.value.code == "cv_no_text_layer"
    assert exc_info.value.http_status == 422


def test_extract_cv_text_legacy_ole_doc_raises_cv_legacy_doc() -> None:
    """File .doc đời cũ (chữ ký OLE D0CF11E0A1B11AE1) báo CvInputError code='cv_legacy_doc'."""
    legacy_doc = bytes.fromhex("D0CF11E0A1B11AE1") + b"\x00" * 128

    with pytest.raises(CvInputError) as exc_info:
        extract_cv_text(
            legacy_doc,
            max_bytes=1_000_000,
            max_pages=10,
            max_chars=20_000,
            min_text_chars=50,
            filename="resume.doc",
        )

    assert exc_info.value.code == "cv_legacy_doc"
    assert exc_info.value.http_status == 422


def test_extract_cv_text_png_raises_cv_unsupported_format() -> None:
    """File nhị phân không hỗ trợ (PNG) báo cv_unsupported_format và không lộ tên file."""
    png_bytes = b"\x89PNG\r\n\x1a\n" + b"\x00" * 64

    with pytest.raises(CvInputError) as exc_info:
        extract_cv_text(
            png_bytes,
            max_bytes=1_000_000,
            max_pages=10,
            max_chars=20_000,
            min_text_chars=50,
            filename="secret_candidate_cv.pdf",
        )

    assert exc_info.value.code == "cv_unsupported_format"
    assert exc_info.value.http_status == 422
    assert "secret_candidate_cv" not in exc_info.value.message
    assert ".pdf" in exc_info.value.message


def test_extract_cv_text_non_docx_zip_raises_cv_unsupported_format() -> None:
    """File zip hợp lệ nhưng thiếu `word/document.xml` báo cv_unsupported_format."""
    plain_zip = _make_zip_bytes({"notes.txt": b"Just a plain zip archive, not a Word file."})

    with pytest.raises(CvInputError) as exc_info:
        extract_cv_text(
            plain_zip,
            max_bytes=1_000_000,
            max_pages=10,
            max_chars=20_000,
            min_text_chars=50,
        )

    assert exc_info.value.code == "cv_unsupported_format"
    assert exc_info.value.http_status == 422


def test_extract_cv_text_docx_zip_bomb_raises_cv_unreadable() -> None:
    """DOCX có tổng dung lượng giải nén vượt giới hạn (zip bomb) bị chặn với cv_unreadable."""
    bomb_zip = _make_zip_bytes({"word/document.xml": b"A" * 50_000})

    with pytest.raises(CvInputError) as exc_info:
        extract_cv_text(
            bomb_zip,
            max_bytes=1_000_000,
            max_pages=10,
            max_chars=20_000,
            min_text_chars=50,
            docx_max_unpacked_bytes=10_000,
            docx_max_entries=100,
        )

    assert exc_info.value.code == "cv_unreadable"
    assert exc_info.value.http_status == 422


def test_extract_cv_text_docx_too_many_entries_raises_cv_unreadable() -> None:
    """Zip có số entry vượt `docx_max_entries` bị chặn ngay với code='cv_unreadable'."""
    entries = {"word/document.xml": b"<w:document/>"}
    for idx in range(15):
        entries[f"extra/item_{idx}.xml"] = b"data"
    many_entries_zip = _make_zip_bytes(entries)

    with pytest.raises(CvInputError) as exc_info:
        extract_cv_text(
            many_entries_zip,
            max_bytes=1_000_000,
            max_pages=10,
            max_chars=20_000,
            min_text_chars=50,
            docx_max_unpacked_bytes=1_000_000,
            docx_max_entries=10,
        )

    assert exc_info.value.code == "cv_unreadable"
    assert exc_info.value.http_status == 422


@pytest.mark.parametrize(
    "bad_zip",
    [
        b"PK\x03\x04corrupted-zip-payload",
        _make_encrypted_flag_docx_zip(),
    ],
    ids=["corrupted_zip", "encrypted_entry_flag"],
)
def test_extract_cv_text_docx_corrupted_or_encrypted_raises_cv_unreadable(
    bad_zip: bytes,
) -> None:
    """Zip hỏng hoặc có entry đặt cờ mã hóa đều báo CvInputError code='cv_unreadable'."""
    with pytest.raises(CvInputError) as exc_info:
        extract_cv_text(
            bad_zip,
            max_bytes=1_000_000,
            max_pages=10,
            max_chars=20_000,
            min_text_chars=50,
        )

    assert exc_info.value.code == "cv_unreadable"
    assert exc_info.value.http_status == 422


def test_extract_cv_text_empty_file_and_short_docx_tex_raise_cv_empty() -> None:
    """File 0 byte hoặc DOCX/TEX có ít chữ hơn min_text_chars báo code='cv_empty'."""
    short_docx = _make_short_docx_bytes("Too short")
    short_tex = b"\\documentclass{article}\\begin{document}Hi\\end{document}"

    for payload in (b"", short_docx, short_tex):
        with pytest.raises(CvInputError) as exc_info:
            extract_cv_text(
                payload,
                max_bytes=1_000_000,
                max_pages=10,
                max_chars=20_000,
                min_text_chars=50,
            )
        assert exc_info.value.code == "cv_empty"
        assert exc_info.value.http_status == 422


def test_extract_cv_text_non_utf8_tex_raises_cv_unreadable() -> None:
    """File TEX không phải UTF-8 báo CvInputError code='cv_unreadable'."""
    bad_tex = b"\\documentclass{article}\n\\begin{document}\n\xff\xfe\\end{document}"

    with pytest.raises(CvInputError) as exc_info:
        extract_cv_text(
            bad_tex,
            max_bytes=1_000_000,
            max_pages=10,
            max_chars=20_000,
            min_text_chars=20,
        )

    assert exc_info.value.code == "cv_unreadable"
    assert exc_info.value.http_status == 422


def test_extract_cv_text_plain_text_without_tex_markers_raises_cv_unsupported_format() -> None:
    """Văn bản thường không có dấu hiệu LaTeX báo code='cv_unsupported_format'."""
    plain = b"Nguyen Van An - AI Engineer Intern - PyTorch, RAG, FastAPI, Docker, PostgreSQL."

    with pytest.raises(CvInputError) as exc_info:
        extract_cv_text(
            plain,
            max_bytes=1_000_000,
            max_pages=10,
            max_chars=20_000,
            min_text_chars=20,
        )

    assert exc_info.value.code == "cv_unsupported_format"
    assert exc_info.value.http_status == 422


def test_extract_cv_text_oversized_cv_raises_cv_too_large() -> None:
    """CV vượt ngưỡng max_bytes báo CvInputError code='cv_too_large' (HTTP 422)."""
    tex_bytes = (
        "\\documentclass{article}\\begin{document}"
        + ("PyTorch RAG pipeline experience. " * 20)
        + "\\end{document}"
    ).encode()

    with pytest.raises(CvInputError) as exc_info:
        extract_cv_text(
            tex_bytes,
            max_bytes=128,
            max_pages=10,
            max_chars=20_000,
            min_text_chars=20,
        )

    assert exc_info.value.code == "cv_too_large"
    assert exc_info.value.http_status == 422


@pytest.mark.parametrize("filename", ["cv.txt", "notes.md"])
def test_extract_cv_text_rejects_non_tex_text_extensions_with_valid_latex(
    filename: str,
) -> None:
    """File chữ mang đuôi khác rỗng và .tex (vd .txt, .md) bị từ chối dù chứa LaTeX hợp lệ."""
    tex_bytes = (
        b"\\documentclass{article}\n"
        b"\\begin{document}\n"
        b"\\section*{Projects}\n"
        b"Built a RAG pipeline using PyTorch, FAISS, BM25, and FastAPI for search.\n"
        b"\\end{document}\n"
    )

    with pytest.raises(CvInputError) as exc_info:
        extract_cv_text(
            tex_bytes,
            max_bytes=1_000_000,
            max_pages=10,
            max_chars=20_000,
            min_text_chars=50,
            filename=filename,
        )

    assert exc_info.value.code == "cv_unsupported_format"
    assert exc_info.value.http_status == 422
    assert filename not in exc_info.value.message


@pytest.mark.parametrize(
    ("filename", "expected_suffix"),
    [
        ("secret_resume.pdf", ".pdf"),
        ("secret_resume.docx", ".docx"),
    ],
)
def test_extract_cv_text_plain_text_with_pdf_or_docx_extension_reports_mismatch(
    filename: str,
    expected_suffix: str,
) -> None:
    """File chữ thường gắn đuôi .pdf/.docx báo cv_unsupported_format kèm nhắc sai định dạng."""
    plain = b"Nguyen Van An - AI Engineer Intern - PyTorch, RAG, FastAPI, Docker, PostgreSQL."

    with pytest.raises(CvInputError) as exc_info:
        extract_cv_text(
            plain,
            max_bytes=1_000_000,
            max_pages=10,
            max_chars=20_000,
            min_text_chars=20,
            filename=filename,
        )

    assert exc_info.value.code == "cv_unsupported_format"
    assert exc_info.value.http_status == 422
    assert expected_suffix in exc_info.value.message
    assert "không đúng định dạng" in exc_info.value.message.lower()
    assert "secret_resume" not in exc_info.value.message


@pytest.mark.parametrize("filename", [None, "resume.tex", "RESUME.TEX", "resume_no_ext"])
def test_extract_cv_text_reads_valid_latex_when_filename_none_or_tex(
    filename: str | None,
) -> None:
    """Không có filename, không đuôi hoặc đuôi .tex với nội dung LaTeX hợp lệ vẫn đọc được."""
    tex_bytes = (
        b"\\documentclass{article}\n"
        b"\\begin{document}\n"
        b"\\section*{Projects}\n"
        b"Built an internal retrieval pipeline using PyTorch, FAISS, and FastAPI.\n"
        b"\\end{document}\n"
    )

    text = extract_cv_text(
        tex_bytes,
        max_bytes=1_000_000,
        max_pages=10,
        max_chars=20_000,
        min_text_chars=50,
        filename=filename,
    )

    assert "PyTorch" in text
    assert "FastAPI" in text


def test_extract_cv_text_docx_huge_gridspan_does_not_hang() -> None:
    """Ô bảng khai `w:gridSpan` khổng lồ (1.000.000) không làm treo CPU và vẫn trích đủ chữ."""
    doc = Document()
    doc.add_paragraph("SUMMARY: AI/ML Engineer Intern experienced in PyTorch, FAISS, and FastAPI.")
    table = doc.add_table(rows=1, cols=2)
    table.cell(0, 0).merge(table.cell(0, 1))
    table.cell(0, 0).text = "Merged GridSpan Cell"
    doc.add_paragraph(
        "PROJECTS: Built retrieval augmented generation service with strict evaluation."
    )
    buf = io.BytesIO()
    doc.save(buf)

    def _inject_huge_gridspan(xml: str) -> str:
        target = '<w:gridSpan w:val="2"/>'
        assert target in xml
        return xml.replace(target, '<w:gridSpan w:val="1000000"/>', 1)

    patched = _patch_docx_document_xml(buf.getvalue(), _inject_huge_gridspan)
    started = time.perf_counter()
    text = extract_cv_text(
        patched,
        max_bytes=1_000_000,
        max_pages=10,
        max_chars=20_000,
        min_text_chars=50,
    )
    elapsed = time.perf_counter() - started

    assert elapsed < 2.0
    assert "SUMMARY: AI/ML Engineer Intern" in text
    assert "Merged GridSpan Cell" in text
    assert "PROJECTS: Built retrieval augmented generation" in text
    assert text.index("SUMMARY:") < text.index("Merged GridSpan Cell") < text.index("PROJECTS:")


def test_extract_cv_text_docx_many_empty_table_rows_does_not_hang() -> None:
    """Bảng chứa 200.000 hàng rỗng bị chặn bởi hạn mức bảng, không treo và giữ đoạn văn hợp lệ."""
    doc = Document()
    doc.add_paragraph(
        "SUMMARY: Experienced AI/ML Engineer building production PyTorch, FAISS, BM25, "
        "FastAPI, Docker, and PostgreSQL retrieval pipelines with rigorous offline evaluation."
    )
    table = doc.add_table(rows=1, cols=1)
    table.cell(0, 0).text = "TRAILING_CELL_AFTER_EMPTY_ROWS"
    buf = io.BytesIO()
    doc.save(buf)

    def _prepend_empty_rows(xml: str) -> str:
        updated, count = re.subn(
            r"<w:tr(?=[ >])",
            "<w:tr/>" * 200_000 + r"\g<0>",
            xml,
            count=1,
        )
        assert count == 1
        return updated

    patched = _patch_docx_document_xml(buf.getvalue(), _prepend_empty_rows)
    started = time.perf_counter()
    text = extract_cv_text(
        patched,
        max_bytes=5 * 1024 * 1024,
        max_pages=10,
        max_chars=20_000,
        min_text_chars=100,
    )
    elapsed = time.perf_counter() - started

    assert elapsed < 5.0
    assert "SUMMARY: Experienced AI/ML Engineer" in text
    assert "TRAILING_CELL_AFTER_EMPTY_ROWS" not in text


def test_extract_cv_text_docx_normal_table_with_gridspan_reads_in_order() -> None:
    """Bảng 2x2 có ô gộp ngang gridSpan=2 vẫn đọc đúng chữ và thứ tự đoạn văn."""
    doc = Document()
    doc.add_paragraph("SUMMARY: AI Engineer Intern experienced in PyTorch and RAG pipelines.")
    table = doc.add_table(rows=2, cols=2)
    table.cell(0, 0).merge(table.cell(0, 1))
    table.cell(0, 0).text = "Core Technical Skills"
    table.cell(1, 0).text = "PyTorch"
    table.cell(1, 1).text = "FastAPI"
    doc.add_paragraph(
        "PROJECTS: Built retrieval augmented generation service with strict evaluation."
    )
    buf = io.BytesIO()
    doc.save(buf)
    docx_bytes = buf.getvalue()

    with zipfile.ZipFile(io.BytesIO(docx_bytes), "r") as archive:
        xml = archive.read("word/document.xml").decode("utf-8")
    assert '<w:gridSpan w:val="2"/>' in xml

    text = extract_cv_text(
        docx_bytes,
        max_bytes=1_000_000,
        max_pages=10,
        max_chars=20_000,
        min_text_chars=50,
    )

    assert text.count("Core Technical Skills") == 1
    assert "PyTorch | FastAPI" in text
    assert (
        text.index("SUMMARY:")
        < text.index("Core Technical Skills")
        < text.index("PyTorch | FastAPI")
        < text.index("PROJECTS:")
    )
