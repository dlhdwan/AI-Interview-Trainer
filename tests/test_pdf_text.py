"""Unit tests cho bộ trích xuất PDF có lớp văn bản `src.knowledge.pdf_text`."""

from pathlib import Path

import pymupdf
import pytest

from src.core.errors import BankValidationError
from src.knowledge.notes_markdown import check_source
from src.knowledge.pdf_text import extract_text_layer_pages, write_pages
from src.knowledge.sources import NoteSource


def _make_fake_text_source(page_count: int = 3) -> NoteSource:
    """Tạo đối tượng NoteSource giả cho PDF có lớp văn bản."""
    return NoteSource(
        slug="fake_rag_guide",
        pdf_name="Fake-RAG-Guide.pdf",
        page_count=page_count,
        language="en",
        image_dir=None,
        expected_questions=None,
        numbered=False,
        default_topic="GenAI_RAG_Agents",
    )


def _create_fake_pdf(pdf_path: Path) -> None:
    """Dựng file PDF giả 3 trang bằng PyMuPDF phục vụ kiểm thử không dùng dữ liệu thật."""
    doc = pymupdf.open()

    # Trang 1: tiêu đề cỡ lớn, nhãn mục chuẩn, câu hỏi kéo dài 2 dòng, footer lặp
    page1 = doc.new_page(width=595, height=842)
    page1.insert_text((50, 70), "1. Hybrid Retrieval Basics", fontsize=20)
    page1.insert_text((50, 115), "Interview Questions and Answers", fontsize=12)
    page1.insert_text((50, 150), "Q: What is hybrid retrieval and why", fontsize=11)
    page1.insert_text((50, 168), "does it improve recall?", fontsize=11)
    page1.insert_text((50, 195), "A: It combines dense embeddings with BM25", fontsize=11)
    page1.insert_text((50, 790), "All rights reserved", fontsize=9)

    # Trang 2: bắt đầu giữa câu trả lời của trang 1, sau đó có thêm Q/A và footer lặp
    page2 = doc.new_page(width=595, height=842)
    page2.insert_text((50, 70), "to match both semantics and exact terms.", fontsize=11)
    page2.insert_text((50, 115), "Q: What does a reranker do?", fontsize=11)
    page2.insert_text((50, 140), "A: It rescores top candidates with a cross-encoder.", fontsize=11)
    page2.insert_text((50, 790), "All rights reserved", fontsize=9)

    # Trang 3: mục Interview Cheatsheet và footer lặp
    page3 = doc.new_page(width=595, height=842)
    page3.insert_text((50, 70), "Interview Cheatsheet", fontsize=12)
    page3.insert_text((50, 105), "Always evaluate retrieval recall before generation.", fontsize=11)
    page3.insert_text((50, 790), "All rights reserved", fontsize=9)

    doc.save(pdf_path)
    doc.close()


def test_extract_text_layer_pages_headers_questions_footer_and_continuation(tmp_path: Path) -> None:
    """Trích 3 trang đúng header text_layer, gộp Q 2 dòng, bỏ footer lặp và gắn tiếp theo."""
    pdf_path = tmp_path / "Fake-RAG-Guide.pdf"
    _create_fake_pdf(pdf_path)
    source = _make_fake_text_source(page_count=3)

    pages = extract_text_layer_pages(pdf_path, source)

    assert len(pages) == 3

    # Kiểm tra dòng 1 header của từng trang
    for page_num, content in enumerate(pages, start=1):
        first_line = content.splitlines()[0]
        expected_header = (
            f"<!-- source_pdf: Fake-RAG-Guide.pdf | source_image: text_layer | page: {page_num} -->"
        )
        assert first_line == expected_header

    # Trang 1: tiêu đề lớn và Q 2 dòng được gộp thành 1 heading ### Q?:
    page1_lines = pages[0].splitlines()
    assert any(line.startswith("## 1. Hybrid Retrieval Basics") for line in page1_lines)
    assert any(
        line.startswith("### Q?:")
        and "hybrid retrieval" in line.lower()
        and "improve recall?" in line.lower()
        for line in page1_lines
    )

    # Footer "All rights reserved" bị bỏ khỏi thân các trang (chỉ có thể nằm trong comment footer)
    for content in pages:
        non_comment_lines = [
            line for line in content.splitlines() if not line.strip().startswith("<!--")
        ]
        assert all("All rights reserved" not in line for line in non_comment_lines)

    # Trang 2 bắt đầu giữa câu trả lời -> dòng 2 có <!-- tiếp theo -->
    page2_lines = pages[1].splitlines()
    assert len(page2_lines) >= 2
    assert page2_lines[1].strip() == "<!-- tiếp theo -->"

    # Trang 3 nhận diện nhãn mục Interview Cheatsheet thành ##
    assert "## Interview Cheatsheet" in pages[2]

    # Đầu ra ghi ra đĩa phải qua kiểm tra của notes_markdown.check_source không có error
    ocr_dir = tmp_path / "ocr_markdown"
    write_pages(pages, ocr_dir / source.slug, force=True)
    result = check_source(ocr_dir, tmp_path / "images", source)
    assert [issue for issue in result.issues if issue.level == "error"] == []


def test_extract_text_layer_page1_plain_text_has_no_continuation_and_passes_check_source(
    tmp_path: Path,
) -> None:
    """Mục 4 & siết test: trang 1 mở bằng văn bản thường không có marker tiếp theo và qua check."""
    pdf_path = tmp_path / "Plain-Start.pdf"
    doc = pymupdf.open()

    # Trang 1: mở đầu trực tiếp bằng văn bản thường (không phải heading/Q)
    page1 = doc.new_page(width=595, height=842)
    page1.insert_text((50, 90), "Preface text introducing retrieval architectures.", fontsize=11)
    page1.insert_text((50, 125), "Q: What is dense retrieval?", fontsize=11)
    page1.insert_text((50, 150), "A: Searching documents with embedding vectors.", fontsize=11)

    # Trang 2: mở đầu giữa đoạn -> có <!-- tiếp theo -->
    page2 = doc.new_page(width=595, height=842)
    page2.insert_text((50, 90), "It captures semantic similarity across synonyms.", fontsize=11)

    doc.save(pdf_path)
    doc.close()

    source = _make_fake_text_source(page_count=2).model_copy(update={"pdf_name": "Plain-Start.pdf"})
    pages = extract_text_layer_pages(pdf_path, source)

    assert "<!-- tiếp theo -->" not in pages[0]
    assert pages[1].splitlines()[1].strip() == "<!-- tiếp theo -->"

    ocr_dir = tmp_path / "ocr_markdown"
    write_pages(pages, ocr_dir / source.slug, force=True)
    result = check_source(ocr_dir, tmp_path / "images", source)
    assert [issue for issue in result.issues if issue.level == "error"] == []


def test_extract_text_layer_multiline_table_header_appends_to_header_row(tmp_path: Path) -> None:
    """Mục 5: ô tiêu đề bảng xuống dòng được nối vào dòng tiêu đề, không nối vào '| --- |'."""
    pdf_path = tmp_path / "Table-Header.pdf"
    doc = pymupdf.open()

    page = doc.new_page(width=595, height=842)
    page.insert_text((50, 80), "Comparison overview for retrieval methods.", fontsize=11)
    # Hàng tiêu đề 2 cột, cột thứ hai xuống dòng ngay dưới (delta_y = 14 <= 11 * 1.75)
    page.insert_text((50, 115), "Method", fontsize=11)
    page.insert_text((220, 115), "Latency", fontsize=11)
    page.insert_text((220, 129), "Profile", fontsize=11)
    # Hàng dữ liệu bên dưới
    page.insert_text((50, 160), "BM25", fontsize=11)
    page.insert_text((220, 160), "Low", fontsize=11)

    doc.save(pdf_path)
    doc.close()

    source = _make_fake_text_source(page_count=1).model_copy(
        update={"pdf_name": "Table-Header.pdf"}
    )
    pages = extract_text_layer_pages(pdf_path, source)
    lines = pages[0].splitlines()

    assert "| Method | Latency Profile |" in lines
    assert "| --- | --- |" in lines
    assert "| BM25 | Low |" in lines


def test_extract_text_layer_pages_raises_bank_validation_error_on_corrupt_pdf(
    tmp_path: Path,
) -> None:
    """Mục 18: PDF hỏng bị bọc thành BankValidationError thay vì văng lỗi thô của PyMuPDF."""
    corrupt_pdf = tmp_path / "Corrupt.pdf"
    corrupt_pdf.write_bytes(b"not a valid pdf binary stream")
    source = _make_fake_text_source(page_count=1).model_copy(update={"pdf_name": "Corrupt.pdf"})

    with pytest.raises(BankValidationError):
        extract_text_layer_pages(corrupt_pdf, source)


def test_extract_text_layer_pages_raises_on_page_count_mismatch(tmp_path: Path) -> None:
    """Báo BankValidationError khi số trang PDF khác source.page_count."""
    pdf_path = tmp_path / "Fake-RAG-Guide.pdf"
    _create_fake_pdf(pdf_path)
    wrong_source = _make_fake_text_source(page_count=5)

    with pytest.raises(BankValidationError):
        extract_text_layer_pages(pdf_path, wrong_source)


def test_write_pages_respects_force_flag(tmp_path: Path) -> None:
    """write_pages không ghi đè file đã có nếu force=False và ghi đè khi force=True."""
    out_dir = tmp_path / "out_md"
    initial_pages = ["<!-- page 1 -->\nNội dung 1", "<!-- page 2 -->\nNội dung 2"]

    written = write_pages(initial_pages, out_dir, force=False)
    assert [path.name for path in written] == ["page_01.md", "page_02.md"]
    assert (out_dir / "page_01.md").read_text(encoding="utf-8") == initial_pages[0]

    with pytest.raises(FileExistsError) as exc_info:
        write_pages(initial_pages, out_dir, force=False)
    assert "page_01.md" in str(exc_info.value)

    updated_pages = ["<!-- page 1 -->\nBản mới 1", "<!-- page 2 -->\nBản mới 2"]
    overwritten = write_pages(updated_pages, out_dir, force=True)
    assert len(overwritten) == 2
    assert (out_dir / "page_01.md").read_text(encoding="utf-8") == updated_pages[0]
