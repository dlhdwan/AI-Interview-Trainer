"""Unit tests cho `src.knowledge.sources` và `src.knowledge.notes_markdown`."""

from pathlib import Path

import pytest

from src.knowledge.notes_markdown import check_source, load_source_pages, segment_source
from src.knowledge.sources import (
    NOTE_SOURCES,
    NoteSource,
    get_source_by_pdf,
    get_source_by_slug,
)


def _make_numbered_source(
    page_count: int = 2,
    expected_questions: int | None = 3,
) -> NoteSource:
    """Tạo NoteSource giả có đánh số câu hỏi kèm thư mục ảnh."""
    return NoteSource(
        slug="fake_numbered",
        pdf_name="Fake_Numbered.pdf",
        page_count=page_count,
        language="vi",
        image_dir="images_fake",
        expected_questions=expected_questions,
        numbered=True,
        default_topic=None,
    )


def _make_unnumbered_text_source(page_count: int = 2) -> NoteSource:
    """Tạo NoteSource giả dạng text_layer không đánh số câu hỏi."""
    return NoteSource(
        slug="fake_text_notes",
        pdf_name="Fake_Text_Notes.pdf",
        page_count=page_count,
        language="en",
        image_dir=None,
        expected_questions=None,
        numbered=False,
        default_topic="GenAI_RAG_Agents",
    )


def _write_fake_image(images_root: Path, image_rel_path: str) -> None:
    """Tạo file ảnh giả rỗng để vượt kiểm tra tồn tại ảnh."""
    image_path = images_root / image_rel_path
    image_path.parent.mkdir(parents=True, exist_ok=True)
    image_path.write_bytes(b"")


def _write_page(
    ocr_dir: Path,
    slug: str,
    page_num: int,
    content: str,
    *,
    newline: str = "\n",
) -> Path:
    """Ghi một file page_XX.md vào thư mục ocr_dir/<slug>/."""
    target = ocr_dir / slug / f"page_{page_num:02d}.md"
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(content.replace("\n", newline).encode("utf-8"))
    return target


def _errors_of(issues: list[object]) -> list[object]:
    """Lọc các issue mức error."""
    return [item for item in issues if getattr(item, "level", None) == "error"]


def _warnings_of(issues: list[object]) -> list[object]:
    """Lọc các issue mức warning."""
    return [item for item in issues if getattr(item, "level", None) == "warning"]


def test_sources_registry_contains_four_configured_sources() -> None:
    """Registry có đúng 4 nguồn chuẩn và hàm tra cứu hoạt động chính xác."""
    assert len(NOTE_SOURCES) == 4
    assert get_source_by_slug("top_26_cau_hoi").default_topic == "Behavioral"
    assert get_source_by_slug("rag_architectures").image_dir is None
    assert get_source_by_pdf("AI_Engineer_Interview_Notes.pdf") is not None
    assert get_source_by_pdf("Khong_Ton_Tai.pdf") is None

    with pytest.raises((KeyError, ValueError)):
        get_source_by_slug("slug_khong_ton_tai")


def test_check_source_numbered_valid_passes_without_errors(tmp_path: Path) -> None:
    """Nguồn có số Q1, Q2 ở trang 1 và Q3 ở trang 2, expected=3, hợp lệ hoàn toàn."""
    ocr_dir = tmp_path / "ocr"
    images_root = tmp_path / "images"
    source = _make_numbered_source(page_count=2, expected_questions=3)

    img1 = "images_fake/page_01_1000.jpg"
    img2 = "images_fake/page_02_1001.jpg"
    _write_fake_image(images_root, img1)
    _write_fake_image(images_root, img2)

    _write_page(
        ocr_dir,
        source.slug,
        1,
        (
            f"<!-- source_pdf: Fake_Numbered.pdf | source_image: {img1} | page: 1 -->\n"
            "### Q1: Bias và Variance khác nhau thế nào?\n"
            "Bias là sai số do giả định đơn giản, Variance là độ nhạy với dữ liệu train.\n"
            "### Q2: Regularization dùng để làm gì?\n"
            "Giảm overfitting bằng cách phạt độ lớn trọng số.\n"
        ),
    )
    _write_page(
        ocr_dir,
        source.slug,
        2,
        (
            f"<!-- source_pdf: Fake_Numbered.pdf | source_image: {img2} | page: 2 -->\n"
            "### Q3: Cross-validation hoạt động ra sao?\n"
            "Chia tập huấn luyện thành k phần để ước lượng độ tổng quát.\n"
        ),
    )

    result = check_source(ocr_dir, images_root, source)

    assert result.question_count == 3
    assert result.expected == 3
    assert _errors_of(result.issues) == []


@pytest.mark.parametrize(
    ("page1_qs", "page2_qs", "expected_q"),
    [
        ("### Q1: Câu 1?\nĐáp 1.\n### Q3: Câu 3?\nĐáp 3.\n", "", 2),  # Nhảy cóc Q2
        ("### Q1: Câu 1?\nĐáp 1.\n### Q1: Trùng?\nĐáp 2.\n", "", 2),  # Trùng Q1
        ("### Q2: Bắt đầu từ 2?\nĐáp 2.\n", "### Q3: Câu 3?\nĐáp 3.\n", 2),  # Không bắt đầu từ 1
        ("### Q1: Câu 1?\nĐáp 1.\n### Q2: Câu 2?\nĐáp 2.\n", "### Q3: Câu 3?\nĐáp 3.\n", 4),
    ],
)
def test_check_source_numbered_sequence_and_expected_errors(
    tmp_path: Path,
    page1_qs: str,
    page2_qs: str,
    expected_q: int,
) -> None:
    """Báo error khi nguồn đánh số bị nhảy cóc, trùng số, sai số đầu hoặc lệch expected."""
    ocr_dir = tmp_path / "ocr"
    images_root = tmp_path / "images"
    source = _make_numbered_source(page_count=2, expected_questions=expected_q)

    img1 = "images_fake/page_01_1000.jpg"
    img2 = "images_fake/page_02_1001.jpg"
    _write_fake_image(images_root, img1)
    _write_fake_image(images_root, img2)

    _write_page(
        ocr_dir,
        source.slug,
        1,
        f"<!-- source_pdf: Fake_Numbered.pdf | source_image: {img1} | page: 1 -->\n{page1_qs}",
    )
    _write_page(
        ocr_dir,
        source.slug,
        2,
        f"<!-- source_pdf: Fake_Numbered.pdf | source_image: {img2} | page: 2 -->\n{page2_qs}",
    )

    result = check_source(ocr_dir, images_root, source)
    assert len(_errors_of(result.issues)) >= 1


def test_check_source_missing_dir_missing_page_and_extra_page_errors(tmp_path: Path) -> None:
    """Báo error khi thiếu thư mục nguồn, thiếu page_02.md hoặc thừa page_05.md."""
    ocr_dir = tmp_path / "ocr"
    images_root = tmp_path / "images"
    source = _make_unnumbered_text_source(page_count=2)

    # Thư mục nguồn chưa tồn tại
    missing_dir_res = check_source(ocr_dir, images_root, source)
    assert len(_errors_of(missing_dir_res.issues)) >= 1

    # Chỉ có page_01.md (thiếu page_02.md)
    _write_page(
        ocr_dir,
        source.slug,
        1,
        (
            "<!-- source_pdf: Fake_Text_Notes.pdf | source_image: text_layer | page: 1 -->\n"
            "### Q?: Câu hỏi 1?\nTrả lời 1.\n"
        ),
    )
    missing_page_res = check_source(ocr_dir, images_root, source)
    assert len(_errors_of(missing_page_res.issues)) >= 1

    # Bổ sung page_02.md và thêm page_05.md ngoài khoảng 1..2
    _write_page(
        ocr_dir,
        source.slug,
        2,
        (
            "<!-- source_pdf: Fake_Text_Notes.pdf | source_image: text_layer | page: 2 -->\n"
            "### Q?: Câu hỏi 2?\nTrả lời 2.\n"
        ),
    )
    _write_page(
        ocr_dir,
        source.slug,
        5,
        (
            "<!-- source_pdf: Fake_Text_Notes.pdf | source_image: text_layer | page: 5 -->\n"
            "### Q?: Câu hỏi thừa?\nTrả lời.\n"
        ),
    )
    extra_page_res = check_source(ocr_dir, images_root, source)
    assert len(_errors_of(extra_page_res.issues)) >= 1


@pytest.mark.parametrize(
    ("header_line", "create_image"),
    [
        ("Khong phai header hop le", True),
        (
            "<!-- source_pdf: Fake_Numbered.pdf | "
            "source_image: images_fake/page_01_1.jpg | page: 9 -->",
            True,
        ),
        (
            "<!-- source_pdf: Wrong.pdf | source_image: images_fake/page_01_1.jpg | page: 1 -->",
            True,
        ),
        (
            "<!-- source_pdf: Fake_Numbered.pdf | "
            "source_image: images_fake/page_01_1.jpg | page: 1 -->",
            False,
        ),
    ],
)
def test_check_source_header_and_missing_image_errors(
    tmp_path: Path,
    header_line: str,
    create_image: bool,
) -> None:
    """Báo error khi header sai cú pháp, lệch số trang, lệch tên PDF hoặc thiếu ảnh nguồn."""
    ocr_dir = tmp_path / "ocr"
    images_root = tmp_path / "images"
    source = _make_numbered_source(page_count=1, expected_questions=1)

    if create_image:
        _write_fake_image(images_root, "images_fake/page_01_1.jpg")

    _write_page(
        ocr_dir,
        source.slug,
        1,
        f"{header_line}\n### Q1: Câu hỏi hợp lệ?\nNội dung trả lời.\n",
    )

    result = check_source(ocr_dir, images_root, source)
    assert len(_errors_of(result.issues)) >= 1


def test_check_source_continuation_marker_rules(tmp_path: Path) -> None:
    """Kiểm tra marker tiếp theo: khớp Q cuối trang trước thì đạt; lệch Q hoặc ở trang 1 thì lỗi."""
    ocr_dir = tmp_path / "ocr"
    images_root = tmp_path / "images"
    source = _make_numbered_source(page_count=2, expected_questions=2)

    img1 = "images_fake/page_01_1.jpg"
    img2 = "images_fake/page_02_1.jpg"
    _write_fake_image(images_root, img1)
    _write_fake_image(images_root, img2)

    page1_base = (
        f"<!-- source_pdf: Fake_Numbered.pdf | source_image: {img1} | page: 1 -->\n"
        "### Q1: Câu 1?\nTrả lời 1.\n"
        "### Q2: Câu 2?\nPhần đầu trả lời 2.\n"
    )
    # Hợp lệ: tiếp theo Q2 khớp Q cuối trang 1
    _write_page(ocr_dir, source.slug, 1, page1_base)
    _write_page(
        ocr_dir,
        source.slug,
        2,
        (
            f"<!-- source_pdf: Fake_Numbered.pdf | source_image: {img2} | page: 2 -->\n"
            "<!-- tiếp theo Q2 -->\n"
            "Phần tiếp nối câu 2.\n"
        ),
    )
    ok_res = check_source(ocr_dir, images_root, source)
    assert _errors_of(ok_res.issues) == []

    # Lỗi: tiếp theo Q1 trong khi Q cuối trang 1 là Q2
    _write_page(
        ocr_dir,
        source.slug,
        2,
        (
            f"<!-- source_pdf: Fake_Numbered.pdf | source_image: {img2} | page: 2 -->\n"
            "<!-- tiếp theo Q1 -->\n"
            "Phần tiếp nối sai số.\n"
        ),
    )
    mismatch_res = check_source(ocr_dir, images_root, source)
    assert len(_errors_of(mismatch_res.issues)) >= 1

    # Lỗi: marker tiếp theo đặt ở trang 1
    _write_page(
        ocr_dir,
        source.slug,
        1,
        (
            f"<!-- source_pdf: Fake_Numbered.pdf | source_image: {img1} | page: 1 -->\n"
            "<!-- tiếp theo Q1 -->\n"
            "### Q1: Câu 1?\nĐáp 1.\n### Q2: Câu 2?\nĐáp 2.\n"
        ),
    )
    _write_page(
        ocr_dir,
        source.slug,
        2,
        (
            f"<!-- source_pdf: Fake_Numbered.pdf | source_image: {img2} | page: 2 -->\n"
            "## Tóm tắt\nOk.\n"
        ),
    )
    page1_marker_res = check_source(ocr_dir, images_root, source)
    assert len(_errors_of(page1_marker_res.issues)) >= 1


def test_check_source_lists_unreadable_marks_without_error(tmp_path: Path) -> None:
    """[?] và [?: ab / cd] được liệt kê đủ 2 mục với đúng trang/dòng và không gây error."""
    ocr_dir = tmp_path / "ocr"
    images_root = tmp_path / "images"
    source = _make_unnumbered_text_source(page_count=1)

    _write_page(
        ocr_dir,
        source.slug,
        1,
        (
            "<!-- source_pdf: Fake_Text_Notes.pdf | source_image: text_layer | page: 1 -->\n"
            "### Q?: Công thức tối ưu là gì?\n"
            "Dòng có chữ mờ [?] cần kiểm tra.\n"
            "Dòng phân vân [?: ab / cd] trong bảng.\n"
        ),
    )

    result = check_source(ocr_dir, images_root, source)

    assert _errors_of(result.issues) == []
    assert len(result.unreadable) == 2
    assert [(m.page, m.line_no, m.mark) for m in result.unreadable] == [
        (1, 3, "[?]"),
        (1, 4, "[?: ab / cd]"),
    ]


def test_check_source_warnings_for_missing_continuation_and_empty_body(tmp_path: Path) -> None:
    """Trang 2 bắt đầu bằng text thường không có marker và câu không có thân sinh warning."""
    ocr_dir = tmp_path / "ocr"
    images_root = tmp_path / "images"
    source = _make_unnumbered_text_source(page_count=2)

    _write_page(
        ocr_dir,
        source.slug,
        1,
        (
            "<!-- source_pdf: Fake_Text_Notes.pdf | source_image: text_layer | page: 1 -->\n"
            "### Q?: Câu hỏi trống thân?\n"
            "### Q?: Câu hỏi có thân?\n"
            "Nội dung đầu trang 1.\n"
        ),
    )
    _write_page(
        ocr_dir,
        source.slug,
        2,
        (
            "<!-- source_pdf: Fake_Text_Notes.pdf | source_image: text_layer | page: 2 -->\n"
            "Văn bản rơi thẳng vào trang 2 không có marker tiếp theo.\n"
        ),
    )

    result = check_source(ocr_dir, images_root, source)

    assert _errors_of(result.issues) == []
    assert len(_warnings_of(result.issues)) >= 2


def test_segment_source_joins_qa_continuation_and_strips_answer_prefix(tmp_path: Path) -> None:
    """Câu Q&A kéo qua trang 2 với <!-- tiếp theo --> gộp thành 1 mẩu, bỏ tiền tố A:."""
    ocr_dir = tmp_path / "ocr"
    source = _make_unnumbered_text_source(page_count=2)

    _write_page(
        ocr_dir,
        source.slug,
        1,
        (
            "<!-- source_pdf: Fake_Text_Notes.pdf | source_image: text_layer | page: 1 -->\n"
            "## 1. Retrieval Fundamentals\n"
            "### Q?: Why use hybrid search?\n"
            "A: Dense vectors capture semantics while\n"
        ),
    )
    _write_page(
        ocr_dir,
        source.slug,
        2,
        (
            "<!-- source_pdf: Fake_Text_Notes.pdf | source_image: text_layer | page: 2 -->\n"
            "<!-- tiếp theo -->\n"
            "BM25 matches exact domain keywords.\n"
        ),
    )

    pages = load_source_pages(ocr_dir, source)
    segments = segment_source(pages, source, min_section_chars=80, max_section_chars=1500)

    qa_segments = [seg for seg in segments if seg.kind == "qa"]
    assert len(qa_segments) == 1
    qa = qa_segments[0]
    assert qa.pages == [1, 2]
    assert qa.chapter_title == "1. Retrieval Fundamentals"
    assert not qa.body.lstrip().startswith("A:")
    assert "Dense vectors capture semantics while BM25 matches exact domain keywords." in qa.body


def test_segment_source_non_qa_continuation_and_interviewer_heading_boundary(
    tmp_path: Path,
) -> None:
    """Mục Key concepts nối sang trang 2 ra 1 section; What interviewers test không là câu hỏi."""
    ocr_dir = tmp_path / "ocr"
    source = _make_unnumbered_text_source(page_count=2)

    _write_page(
        ocr_dir,
        source.slug,
        1,
        (
            "<!-- source_pdf: Fake_Text_Notes.pdf | source_image: text_layer | page: 1 -->\n"
            "## Table of Contents\n"
            "- Chapter 1\n- Chapter 2\n\n"
            "## 1. Chapter\n"
            "### Key concepts\n"
            "Transformers rely on self-attention to relate distant tokens in a sequence while\n"
        ),
    )
    _write_page(
        ocr_dir,
        source.slug,
        2,
        (
            "<!-- source_pdf: Fake_Text_Notes.pdf | source_image: text_layer | page: 2 -->\n"
            "<!-- tiếp theo -->\n"
            "positional encodings inject token order information for parallel training.\n\n"
            "## Sample Q&As\n\n"
            "### Q?: What is attention scaling?\n"
            "Dividing by sqrt(d_k) keeps dot products from pushing softmax into saturation.\n"
            "### What interviewers test\n"
            "They check whether you understand gradient vanishing in softmax saturation "
            "and can explain variance scaling mathematically during a technical screen.\n"
            "### Q?: Why multi-head attention?\n"
            "Multiple heads attend to different representation subspaces in parallel.\n"
        ),
    )

    pages = load_source_pages(ocr_dir, source)
    segments = segment_source(pages, source, min_section_chars=80, max_section_chars=1500)

    qa_segments = [seg for seg in segments if seg.kind == "qa"]
    section_segments = [seg for seg in segments if seg.kind == "section"]

    # Chỉ có đúng 2 câu hỏi; "What interviewers test" không bị đếm là Q và ngắt Q trước đó
    assert len(qa_segments) == 2
    assert "gradient vanishing" not in qa_segments[0].body
    assert all("Table of Contents" not in (s.section_title or "") for s in section_segments)
    assert all(
        (s.section_title != "Sample Q&As") or ("gradient vanishing" in s.body)
        for s in section_segments
    )

    # Mục Key concepts nối trang 1 -> trang 2 thành 1 section với chapter_title == "1. Chapter"
    key_sections = [s for s in section_segments if "self-attention" in s.body]
    assert len(key_sections) == 1
    assert key_sections[0].pages == [1, 2]
    assert key_sections[0].chapter_title == "1. Chapter"
    assert "positional encodings" in key_sections[0].body


def test_segment_source_splits_long_section_preserving_table_rows(tmp_path: Path) -> None:
    """Mục dài ~4000 ký tự với max_section_chars=1500 tách >= 3 mẩu và không cắt giữa hàng bảng."""
    ocr_dir = tmp_path / "ocr"
    source = _make_unnumbered_text_source(page_count=1)

    paragraphs = [
        f"Paragraph {idx}: " + ("Detailed engineering notes on retrieval chunking. " * 5)
        for idx in range(1, 13)
    ]
    table_lines = [
        "| Metric | Formula | Purpose |",
        "| --- | --- | --- |",
        *[
            f"| Metric_{idx:02d} | TP / (TP + FP + {idx}) | Evaluates ranking quality step {idx} |"
            for idx in range(1, 16)
        ],
    ]
    long_body = "\n\n".join(paragraphs) + "\n\n" + "\n".join(table_lines) + "\n"
    assert len(long_body) > 3800

    _write_page(
        ocr_dir,
        source.slug,
        1,
        (
            "<!-- source_pdf: Fake_Text_Notes.pdf | source_image: text_layer | page: 1 -->\n"
            "## 2. Evaluation Cheat Sheet\n"
            f"{long_body}"
        ),
    )

    pages = load_source_pages(ocr_dir, source)
    segments = segment_source(pages, source, min_section_chars=80, max_section_chars=1500)
    section_segments = [seg for seg in segments if seg.kind == "section"]

    assert len(section_segments) >= 3
    for seg in section_segments:
        assert len(seg.body) <= 1500
        for line in seg.body.splitlines():
            stripped = line.strip()
            if stripped.startswith("|"):
                assert stripped.endswith("|")


def test_segment_source_crlf_and_lf_produce_identical_segments(tmp_path: Path) -> None:
    """Đầu vào dùng CRLF và LF cho ra kết quả segment_source giống hệt nhau và xác định."""
    source = _make_unnumbered_text_source(page_count=1)
    content = (
        "<!-- source_pdf: Fake_Text_Notes.pdf | source_image: text_layer | page: 1 -->\n"
        "## 1. Basics\n"
        "### Q?: What is F1-score?\n"
        "A: Harmonic mean of precision and recall.\n"
    )

    lf_dir = tmp_path / "lf"
    crlf_dir = tmp_path / "crlf"
    _write_page(lf_dir, source.slug, 1, content, newline="\n")
    _write_page(crlf_dir, source.slug, 1, content, newline="\r\n")

    lf_segments = segment_source(
        load_source_pages(lf_dir, source), source, min_section_chars=80, max_section_chars=1500
    )
    crlf_segments = segment_source(
        load_source_pages(crlf_dir, source), source, min_section_chars=80, max_section_chars=1500
    )

    assert lf_segments == crlf_segments
    assert lf_segments == segment_source(
        load_source_pages(lf_dir, source), source, min_section_chars=80, max_section_chars=1500
    )


def test_segment_source_preserves_code_fence_and_blank_line_across_continuation(
    tmp_path: Path,
) -> None:
    """Mục 6: không nối dòng trong code block khi ghép trang và giữ dòng trống trước bảng."""
    ocr_dir = tmp_path / "ocr"
    source = _make_unnumbered_text_source(page_count=2)

    # Ca 1: code block mở ở trang 1 và tiếp sang trang 2 với <!-- tiếp theo -->
    _write_page(
        ocr_dir,
        source.slug,
        1,
        (
            "<!-- source_pdf: Fake_Text_Notes.pdf | source_image: text_layer | page: 1 -->\n"
            "## 1. Python Pipeline\n"
            "### Q?: Ví dụ dùng scaler đúng cách?\n"
            "```python\n"
            "scaler.fit(X_train)\n"
        ),
    )
    _write_page(
        ocr_dir,
        source.slug,
        2,
        (
            "<!-- source_pdf: Fake_Text_Notes.pdf | source_image: text_layer | page: 2 -->\n"
            "<!-- tiếp theo -->\n"
            "X_test_scaled = scaler.transform(X_test)\n"
            "```\n"
        ),
    )
    code_segments = segment_source(
        load_source_pages(ocr_dir, source), source, min_section_chars=80, max_section_chars=1500
    )
    qa_code = [seg for seg in code_segments if seg.kind == "qa"][0]
    assert "scaler.fit(X_train)\nX_test_scaled = scaler.transform(X_test)" in qa_code.body
    assert "scaler.fit(X_train) X_test_scaled" not in qa_code.body

    # Ca 2: trang 1 kết thúc bằng dòng trống, trang 2 mở bằng bảng -> giữ nguyên dòng trống
    table_ocr_dir = tmp_path / "ocr_table"
    _write_page(
        table_ocr_dir,
        source.slug,
        1,
        (
            "<!-- source_pdf: Fake_Text_Notes.pdf | source_image: text_layer | page: 1 -->\n"
            "## 1. Retrieval Overview\n"
            "### Q?: Các thành phần chính của hybrid search là gì?\n"
            "Hệ thống kết hợp hai nhánh tìm kiếm độc lập.\n"
            "\n"
        ),
    )
    _write_page(
        table_ocr_dir,
        source.slug,
        2,
        (
            "<!-- source_pdf: Fake_Text_Notes.pdf | source_image: text_layer | page: 2 -->\n"
            "<!-- tiếp theo -->\n"
            "| Component | Role |\n"
            "| --- | --- |\n"
            "| BM25 | Lexical matching |\n"
        ),
    )
    table_segments = segment_source(
        load_source_pages(table_ocr_dir, source),
        source,
        min_section_chars=80,
        max_section_chars=1500,
    )
    qa_table = [seg for seg in table_segments if seg.kind == "qa"][0]
    assert "Hệ thống kết hợp hai nhánh tìm kiếm độc lập.\n\n| Component | Role |" in qa_table.body


@pytest.mark.parametrize("bad_filename", ["page_1.md", "page_001.md", "page_abc.md"])
def test_check_source_rejects_malformed_page_filenames(
    tmp_path: Path,
    bad_filename: str,
) -> None:
    """Mục 7: chỉ chấp nhận tên page_XX.md; file page_*.md sai quy cách sinh error và báo thiếu."""
    ocr_dir = tmp_path / "ocr"
    images_root = tmp_path / "images"
    source = _make_unnumbered_text_source(page_count=1)

    target = ocr_dir / source.slug / bad_filename
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(
        (
            "<!-- source_pdf: Fake_Text_Notes.pdf | source_image: text_layer | page: 1 -->\n"
            "### Q?: Câu hỏi giả?\nNội dung trả lời.\n"
        ),
        encoding="utf-8",
    )

    result = check_source(ocr_dir, images_root, source)
    errors = _errors_of(result.issues)

    assert any(bad_filename in getattr(err, "message", "") for err in errors)
    assert any("Thiếu file page_01.md" in getattr(err, "message", "") for err in errors)


def test_check_source_numbered_rejects_unnumbered_q_and_avoids_cascading_duplicate_error(
    tmp_path: Path,
) -> None:
    """Mục 8: nguồn đánh số cấm Q?; trùng số Q không cập nhật expected để tránh lỗi dây chuyền."""
    ocr_dir = tmp_path / "ocr"
    images_root = tmp_path / "images"
    img1 = "images_fake/page_01_1.jpg"
    _write_fake_image(images_root, img1)

    # 1. Nguồn numbered=True nhưng dùng Q? -> báo error
    qmark_source = _make_numbered_source(page_count=1, expected_questions=1)
    _write_page(
        ocr_dir,
        qmark_source.slug,
        1,
        (
            f"<!-- source_pdf: Fake_Numbered.pdf | source_image: {img1} | page: 1 -->\n"
            "### Q?: Câu hỏi không đánh số?\nNội dung trả lời.\n"
        ),
    )
    qmark_result = check_source(ocr_dir, images_root, qmark_source)
    assert any("Q?" in getattr(err, "message", "") for err in _errors_of(qmark_result.issues))

    # 2. Q1, Q2, Q1 (trùng), Q3 -> chỉ 1 lỗi trùng Q1, không báo Q3 không liên tục
    dup_ocr = tmp_path / "ocr_dup"
    dup_source = _make_numbered_source(page_count=1, expected_questions=4)
    _write_page(
        dup_ocr,
        dup_source.slug,
        1,
        (
            f"<!-- source_pdf: Fake_Numbered.pdf | source_image: {img1} | page: 1 -->\n"
            "### Q1: Câu 1?\nĐáp 1.\n"
            "### Q2: Câu 2?\nĐáp 2.\n"
            "### Q1: Trùng 1?\nĐáp trùng.\n"
            "### Q3: Câu 3 hợp lệ?\nĐáp 3.\n"
        ),
    )
    dup_result = check_source(dup_ocr, images_root, dup_source)
    dup_errors = _errors_of(dup_result.issues)

    assert len(dup_errors) == 1
    assert "Q1" in getattr(dup_errors[0], "message", "")
    assert all("không liên tục" not in getattr(err, "message", "") for err in dup_errors)


def test_skip_pages_excluded_from_segments_but_checked_by_check_source(tmp_path: Path) -> None:
    """Mục 12: rag_architectures bỏ trang {1, 2} khi cắt mẩu; check_source vẫn kiểm đủ trang."""
    assert get_source_by_slug("rag_architectures").skip_pages == frozenset({1, 2})

    ocr_dir = tmp_path / "ocr"
    images_root = tmp_path / "images"
    source = _make_unnumbered_text_source(page_count=3).model_copy(
        update={"skip_pages": frozenset({1, 2})}
    )

    _write_page(
        ocr_dir,
        source.slug,
        1,
        (
            "<!-- source_pdf: Fake_Text_Notes.pdf | source_image: text_layer | page: 1 -->\n"
            "## Cover Page\n"
            "Author contact: cover_author@example.com for mock copyright notice.\n"
            "Extra filler text to exceed eighty characters on cover page for testing.\n"
        ),
    )
    _write_page(
        ocr_dir,
        source.slug,
        2,
        (
            "<!-- source_pdf: Fake_Text_Notes.pdf | source_image: text_layer | page: 2 -->\n"
            "## Copyright Notice\n"
            "Legal contact: legal_notice@example.com with mock publication rights.\n"
            "Extra filler text to exceed eighty characters on copyright page for testing.\n"
        ),
    )
    _write_page(
        ocr_dir,
        source.slug,
        3,
        (
            "<!-- source_pdf: Fake_Text_Notes.pdf | source_image: text_layer | page: 3 -->\n"
            "## 1. Real Chapter\n"
            "### Q?: What is RAG?\n"
            "A: Retrieval-augmented generation grounds responses in retrieved passages.\n"
        ),
    )

    # Đủ 3 trang -> check_source không có error
    ok_res = check_source(ocr_dir, images_root, source)
    assert _errors_of(ok_res.issues) == []

    # Cắt mẩu phải bỏ hoàn toàn trang 1 và trang 2
    pages = load_source_pages(ocr_dir, source)
    segments = segment_source(pages, source, min_section_chars=80, max_section_chars=1500)
    assert len(segments) == 1
    assert segments[0].pages == [3]
    assert all("cover_author@example.com" not in seg.body for seg in segments)
    assert all("legal_notice@example.com" not in seg.body for seg in segments)

    # Xóa trang 1 (dù nằm trong skip_pages) -> check_source vẫn phải báo thiếu page_01.md
    (ocr_dir / source.slug / "page_01.md").unlink()
    missing_res = check_source(ocr_dir, images_root, source)
    missing_errors = _errors_of(missing_res.issues)
    assert any("page_01.md" in getattr(err, "message", "") for err in missing_errors)


def test_segment_source_section_includes_heading_page_when_body_starts_on_next_page(
    tmp_path: Path,
) -> None:
    """Mục 20: mẩu note_section gồm cả trang chứa heading ## dù nội dung bắt đầu ở trang sau."""
    ocr_dir = tmp_path / "ocr"
    source = _make_unnumbered_text_source(page_count=2)

    _write_page(
        ocr_dir,
        source.slug,
        1,
        (
            "<!-- source_pdf: Fake_Text_Notes.pdf | source_image: text_layer | page: 1 -->\n"
            "## 1. Evaluation Strategy\n"
        ),
    )
    _write_page(
        ocr_dir,
        source.slug,
        2,
        (
            "<!-- source_pdf: Fake_Text_Notes.pdf | source_image: text_layer | page: 2 -->\n"
            "<!-- tiếp theo -->\n"
            "Always evaluate retrieval recall and MRR before optimizing generator prompts "
            "across production retrieval pipelines.\n"
        ),
    )

    pages = load_source_pages(ocr_dir, source)
    segments = segment_source(pages, source, min_section_chars=80, max_section_chars=1500)
    section_segments = [seg for seg in segments if seg.kind == "section"]

    assert len(section_segments) == 1
    assert section_segments[0].section_title == "1. Evaluation Strategy"
    assert section_segments[0].pages == [1, 2]
