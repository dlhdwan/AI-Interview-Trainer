"""Unit tests cho các script CLI trong `scripts/` (ocr_ingest, validate_bank, ingest_notes)."""

import json
from collections.abc import Callable
from pathlib import Path

import pymupdf
import pytest

from scripts import ingest_notes, ocr_ingest, validate_bank
from src.core.config import get_settings
from src.knowledge import sources as knowledge_sources
from src.knowledge.sources import NoteSource


def _write_valid_bank_pair(base_dir: Path) -> tuple[Path, Path, str, str]:
    """Tạo cặp concept_questions.json và project_probing_patterns.json hợp lệ trong tmp_path."""
    secret_key = "SECRET_RUBRIC_KEY_PHRASE_9911"
    secret_trap = "SECRET_RUBRIC_TRAP_PHRASE_8822"

    concept_path = base_dir / "concept_questions.json"
    concept_path.write_text(
        json.dumps(
            {
                "schema_version": 1,
                "questions": [
                    {
                        "id": "cli_q1",
                        "topic": "ML_Fundamentals",
                        "difficulty_tier": "fundamental",
                        "question": "Cross-validation giúp đánh giá mô hình như thế nào?",
                        "must_have_keys": [
                            {"key": f"{secret_key} chia k tập không chồng lấn.", "points": 5.0},
                            {"key": "Giảm phương sai ước lượng độ chính xác.", "points": 5.0},
                        ],
                        "red_flags": [
                            {
                                "trap": f"{secret_trap} dùng tập test để chọn siêu tham số.",
                                "penalty": 2.5,
                                "critical": True,
                            }
                        ],
                        "review_status": "draft",
                        "reviewed_by": None,
                        "reviewed_at": None,
                        "source": None,
                    }
                ],
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )

    categories = ("data_leakage", "model_baseline", "loss_metric", "failure_practicality")
    patterns = [
        {
            "id": f"cli_pat_{cat}",
            "category": cat,
            "intent": f"Kiểm tra quyết định thiết kế cho nhóm {cat}.",
            "review_status": "draft",
            "reviewed_by": None,
            "reviewed_at": None,
            "templates": [
                {"lang": "vi", "text": f"Bạn đã xử lý khía cạnh {cat} trong dự án thế nào?"},
                {"lang": "en", "text": f"How did you approach {cat} in your implementation?"},
            ],
        }
        for cat in categories
    ]
    patterns_path = base_dir / "project_probing_patterns.json"
    patterns_path.write_text(
        json.dumps({"schema_version": 1, "patterns": patterns}, ensure_ascii=False),
        encoding="utf-8",
    )
    return concept_path, patterns_path, secret_key, secret_trap


def test_validate_bank_cli_valid_invalid_missing_and_no_secret_output(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """scripts.validate_bank trả 0 khi hợp lệ, 1 khi lỗi/thiếu file và không in key/trap."""
    concept_path, patterns_path, secret_key, secret_trap = _write_valid_bank_pair(tmp_path)
    missing_ocr = tmp_path / "no_ocr"

    rc_ok = validate_bank.main(
        [
            "--concept",
            str(concept_path),
            "--patterns",
            str(patterns_path),
            "--ocr-dir",
            str(missing_ocr),
        ]
    )
    captured_ok = capsys.readouterr()

    assert rc_ok == 0
    assert secret_key not in captured_ok.out
    assert secret_trap not in captured_ok.out
    assert secret_key not in captured_ok.err
    assert secret_trap not in captured_ok.err

    # File thiếu -> exit 1
    rc_missing = validate_bank.main(
        [
            "--concept",
            str(tmp_path / "missing.json"),
            "--patterns",
            str(patterns_path),
            "--ocr-dir",
            str(missing_ocr),
        ]
    )
    capsys.readouterr()
    assert rc_missing == 1

    # Concept có lỗi -> exit 1 và vẫn không in chuỗi key/trap
    bad_concept_path = tmp_path / "bad_concept.json"
    bad_concept_path.write_text(
        json.dumps(
            {
                "schema_version": 1,
                "questions": [
                    {
                        "id": "bad_cli_q",
                        "topic": "ML_Fundamentals",
                        "difficulty_tier": "fundamental",
                        "question": "Câu hỏi có tổng điểm sai để kiểm tra CLI?",
                        "must_have_keys": [{"key": secret_key, "points": 4.0}],
                        "red_flags": [{"trap": secret_trap, "penalty": 2.0, "critical": False}],
                        "review_status": "draft",
                    }
                ],
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    rc_err = validate_bank.main(
        [
            "--concept",
            str(bad_concept_path),
            "--patterns",
            str(patterns_path),
            "--ocr-dir",
            str(missing_ocr),
        ]
    )
    captured_err = capsys.readouterr()
    assert rc_err == 1
    assert secret_key not in captured_err.out
    assert secret_trap not in captured_err.out


def test_ingest_notes_cli_builds_index_and_checks_staleness(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """scripts.ingest_notes dựng index với --provider fake và --check-stale báo đúng exit code."""
    bank_dir = tmp_path / "interview_bank"
    bank_dir.mkdir(parents=True)
    concept_path, _, _, _ = _write_valid_bank_pair(bank_dir)
    out_dir = tmp_path / "out_vector_db"

    monkeypatch.setenv("INTERVIEW_BANK_DIR", str(bank_dir))
    monkeypatch.setenv("VECTOR_DB_DIR", str(out_dir))
    get_settings.cache_clear()
    try:
        # Chưa có index -> --check-stale trả 1
        assert ingest_notes.main(["--check-stale", "--out", str(out_dir)]) == 1

        # Dựng index bằng provider fake -> trả 0 và ghi đủ 4 file
        rc_build = ingest_notes.main(["--provider", "fake", "--no-notes", "--out", str(out_dir)])
        assert rc_build == 0
        for filename in ("embeddings.npy", "chunks.json", "bm25_tokens.json", "manifest.json"):
            assert (out_dir / filename).is_file()

        # Ngay sau khi dựng với --no-notes -> --check-stale --no-notes trả 0
        assert ingest_notes.main(["--check-stale", "--no-notes", "--out", str(out_dir)]) == 0

        # Khi xuất hiện thư mục ocr_markdown nhưng index không kèm notes -> --check-stale trả 1
        ocr_page = bank_dir / "ocr_markdown" / "rag_architectures" / "page_01.md"
        ocr_page.parent.mkdir(parents=True, exist_ok=True)
        ocr_page.write_text(
            "<!-- source_pdf: RAG-Architectures-for-AI-Engineers.pdf | "
            "source_image: text_layer | page: 1 -->\n## 1. Intro\n",
            encoding="utf-8",
        )
        assert ingest_notes.main(["--check-stale", "--out", str(out_dir)]) == 1
        assert ingest_notes.main(["--check-stale", "--no-notes", "--out", str(out_dir)]) == 0

        # Sửa concept_questions.json -> --check-stale --no-notes trả 1
        concept_path.write_text(
            concept_path.read_text(encoding="utf-8") + "\n",
            encoding="utf-8",
        )
        assert ingest_notes.main(["--check-stale", "--no-notes", "--out", str(out_dir)]) == 1
    finally:
        get_settings.cache_clear()


def test_ingest_notes_check_stale_exits_1_on_missing_or_corrupt_index(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Mục 10 & siết test: --check-stale trả 1 và ghi stderr khi index thiếu hoặc hỏng."""
    bank_dir = tmp_path / "interview_bank"
    bank_dir.mkdir(parents=True)
    _write_valid_bank_pair(bank_dir)
    out_dir = tmp_path / "out_vector_db"

    monkeypatch.setenv("INTERVIEW_BANK_DIR", str(bank_dir))
    monkeypatch.setenv("VECTOR_DB_DIR", str(out_dir))
    get_settings.cache_clear()
    try:
        # 1. Thư mục index chưa tồn tại -> exit 1 + stderr
        assert ingest_notes.main(["--check-stale", "--no-notes", "--out", str(out_dir)]) == 1
        assert capsys.readouterr().err.strip() != ""

        # Dựng index hợp lệ và lưu bản gốc
        assert ingest_notes.main(["--provider", "fake", "--no-notes", "--out", str(out_dir)]) == 0
        capsys.readouterr()
        names = ("embeddings.npy", "chunks.json", "bm25_tokens.json", "manifest.json")
        originals = {name: (out_dir / name).read_bytes() for name in names}

        def restore() -> None:
            for name, content in originals.items():
                (out_dir / name).write_bytes(content)

        # 2. manifest.json hỏng -> không văng traceback, in stderr, exit 1
        (out_dir / "manifest.json").write_text("{broken json", encoding="utf-8")
        assert ingest_notes.main(["--check-stale", "--no-notes", "--out", str(out_dir)]) == 1
        err_manifest = capsys.readouterr().err
        assert err_manifest.strip() != ""
        assert "Traceback" not in err_manifest
        restore()

        # 3. Thiếu embeddings.npy (manifest.json vẫn còn) -> không được báo còn mới, phải exit 1
        (out_dir / "embeddings.npy").unlink()
        assert ingest_notes.main(["--check-stale", "--no-notes", "--out", str(out_dir)]) == 1
        captured_missing = capsys.readouterr()
        assert "còn mới" not in captured_missing.out
        assert captured_missing.err.strip() != ""
        restore()

        # 4. Sửa 1 byte trong chunks.json -> lệch hash -> exit 1 + stderr
        (out_dir / "chunks.json").write_bytes(originals["chunks.json"] + b" ")
        assert ingest_notes.main(["--check-stale", "--no-notes", "--out", str(out_dir)]) == 1
        assert capsys.readouterr().err.strip() != ""
    finally:
        get_settings.cache_clear()


def test_ocr_ingest_cli_check_and_extract_pdf(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """scripts.ocr_ingest hỗ trợ extract-pdf, check và trả mã 0/1/2 đúng quy ước."""
    fake_rag = NoteSource(
        slug="rag_architectures",
        pdf_name="RAG-Architectures-for-AI-Engineers.pdf",
        page_count=1,
        language="en",
        image_dir=None,
        expected_questions=None,
        numbered=False,
        default_topic="GenAI_RAG_Agents",
    )

    bank_dir = tmp_path / "interview_bank"
    bank_dir.mkdir(parents=True)
    pdf_path = bank_dir / fake_rag.pdf_name

    # Dựng PDF giả 1 trang
    doc = pymupdf.open()
    page = doc.new_page(width=595, height=842)
    page.insert_text((50, 70), "1. RAG Basics", fontsize=20)
    page.insert_text((50, 120), "Q: What is chunking?", fontsize=11)
    page.insert_text((50, 145), "A: Splitting documents into retrievable pieces.", fontsize=11)
    doc.save(pdf_path)
    doc.close()

    monkeypatch.setenv("INTERVIEW_BANK_DIR", str(bank_dir))
    monkeypatch.setattr(knowledge_sources, "NOTE_SOURCES", (fake_rag,))
    monkeypatch.setattr(ocr_ingest, "NOTE_SOURCES", (fake_rag,), raising=False)
    get_settings.cache_clear()
    try:
        # Trích xuất PDF lần đầu -> exit 0
        assert ocr_ingest.main(["extract-pdf"]) == 0
        assert (bank_dir / "ocr_markdown" / "rag_architectures" / "page_01.md").is_file()

        # Kiểm tra markdown vừa trích -> exit 0 và in tên nguồn
        rc_check = ocr_ingest.main(["check", "--source", "rag_architectures"])
        captured = capsys.readouterr()
        assert rc_check == 0
        assert "rag_architectures" in captured.out

        # Làm hỏng header rồi chạy check -> exit 1
        (bank_dir / "ocr_markdown" / "rag_architectures" / "page_01.md").write_text(
            "Header hong\n",
            encoding="utf-8",
        )
        assert ocr_ingest.main(["check", "--source", "rag_architectures"]) == 1

        # Sai tham số -> argparse thoát với mã 2
        with pytest.raises(SystemExit) as exc_info:
            ocr_ingest.main(["lenh-khong-ton-tai"])
        assert exc_info.value.code == 2
    finally:
        get_settings.cache_clear()


def test_cli_scripts_handle_corrupt_pdf_and_invalid_utf8_cleanly(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Mục 18: các script CLI bắt PDF hỏng/UTF-8 sai, in 1 dòng ra stderr và exit 1."""
    fake_rag = NoteSource(
        slug="rag_architectures",
        pdf_name="RAG-Architectures-for-AI-Engineers.pdf",
        page_count=1,
        language="en",
        image_dir=None,
        expected_questions=None,
        numbered=False,
        default_topic="GenAI_RAG_Agents",
    )
    bank_dir = tmp_path / "interview_bank"
    bank_dir.mkdir(parents=True)
    out_dir = tmp_path / "vector_db"

    # 1. ocr_ingest extract-pdf gặp PDF hỏng -> 1 dòng stderr, exit 1
    (bank_dir / fake_rag.pdf_name).write_bytes(b"corrupt pdf bytes")
    monkeypatch.setenv("INTERVIEW_BANK_DIR", str(bank_dir))
    monkeypatch.setenv("VECTOR_DB_DIR", str(out_dir))
    monkeypatch.setattr(knowledge_sources, "NOTE_SOURCES", (fake_rag,))
    monkeypatch.setattr(ocr_ingest, "NOTE_SOURCES", (fake_rag,), raising=False)
    get_settings.cache_clear()
    try:
        rc_pdf = ocr_ingest.main(["extract-pdf"])
        err_pdf = capsys.readouterr().err.strip()
        assert rc_pdf == 1
        assert len(err_pdf.splitlines()) == 1
        assert "Traceback" not in err_pdf

        # 2. ocr_ingest check gặp markdown sai UTF-8 -> 1 dòng stderr, exit 1
        bad_rag_md = bank_dir / "ocr_markdown" / "rag_architectures" / "page_01.md"
        bad_rag_md.parent.mkdir(parents=True, exist_ok=True)
        bad_rag_md.write_bytes(b"\xff\xfe\x80")
        rc_check = ocr_ingest.main(["check", "--source", "rag_architectures"])
        err_check = capsys.readouterr().err.strip()
        assert rc_check == 1
        assert len(err_check.splitlines()) == 1
        assert "Traceback" not in err_check
    finally:
        get_settings.cache_clear()

    # 3. validate_bank gặp markdown nguồn sai UTF-8 -> 1 dòng stderr, exit 1
    _, patterns_path, _, _ = _write_valid_bank_pair(bank_dir)
    concept_with_source = bank_dir / "concept_with_source.json"
    concept_with_source.write_text(
        json.dumps(
            {
                "schema_version": 1,
                "questions": [
                    {
                        "id": "utf8_q1",
                        "topic": "ML_Fundamentals",
                        "difficulty_tier": "fundamental",
                        "question": "Câu hỏi kiểm tra xử lý lỗi UTF-8 ở trang nguồn?",
                        "must_have_keys": [{"key": "Ý chính duy nhất.", "points": 10.0}],
                        "red_flags": [],
                        "review_status": "draft",
                        "source": {
                            "file": "AI_Engineer_Interview_Notes.pdf",
                            "page": 1,
                            "question_label": "Q?",
                        },
                    }
                ],
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    bad_ai_md = bank_dir / "ocr_markdown" / "ai_engineer_notes" / "page_01.md"
    bad_ai_md.parent.mkdir(parents=True, exist_ok=True)
    bad_ai_md.write_bytes(b"\xff\xfe\x80")

    monkeypatch.undo()
    monkeypatch.setenv("INTERVIEW_BANK_DIR", str(bank_dir))
    monkeypatch.setenv("VECTOR_DB_DIR", str(out_dir))
    get_settings.cache_clear()
    try:
        rc_val = validate_bank.main(
            [
                "--concept",
                str(concept_with_source),
                "--patterns",
                str(patterns_path),
                "--ocr-dir",
                str(bank_dir / "ocr_markdown"),
            ]
        )
        err_val = capsys.readouterr().err.strip()
        assert rc_val == 1
        assert len(err_val.splitlines()) == 1
        assert "Traceback" not in err_val

        # 4. ingest_notes gặp markdown sai UTF-8 -> 1 dòng stderr, exit 1
        rc_ing = ingest_notes.main(["--provider", "fake", "--out", str(out_dir)])
        err_ing = capsys.readouterr().err.strip()
        assert rc_ing == 1
        assert len(err_ing.splitlines()) == 1
        assert "Traceback" not in err_ing
    finally:
        get_settings.cache_clear()


@pytest.mark.parametrize(
    ("entry_point", "argv"),
    [
        (validate_bank.main, []),
        (ingest_notes.main, ["--provider", "fake", "--no-notes"]),
        (ingest_notes.main, ["--check-stale"]),
    ],
    ids=["validate_bank", "ingest_notes", "ingest_notes_check_stale"],
)
def test_cli_invalid_settings_exits_1_without_leaking_secrets(
    entry_point: Callable[[list[str] | None], int],
    argv: list[str],
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """CLI bắt ValidationError cấu hình, trả exit 1 và không lộ khóa API hay traceback."""
    fake_llm_key = "sk-FAKE-SECRET-123"
    fake_emb_key = "emb-FAKE-SECRET-456"

    monkeypatch.setenv("APP_ENV", "bogus")
    monkeypatch.setenv("LLM_API_KEY", fake_llm_key)
    monkeypatch.setenv("EMBEDDING_API_KEY", fake_emb_key)
    get_settings.cache_clear()
    try:
        rc = entry_point(argv)
    finally:
        get_settings.cache_clear()

    captured = capsys.readouterr()
    combined = captured.out + captured.err
    assert rc == 1
    assert captured.err.strip() != ""
    assert fake_llm_key not in combined
    assert fake_emb_key not in combined
    assert "bogus" not in combined
    assert "Traceback" not in combined
