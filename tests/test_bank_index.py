"""Unit tests cho dựng và nạp index RAG trong `src.agent1_evaluator.bank_index`."""

import hashlib
import json
from pathlib import Path

import numpy as np
import pytest

from src.adapters.fake_embedding import FakeEmbeddingClient
from src.agent1_evaluator import bank_index
from src.agent1_evaluator.bank_index import (
    build_chunks,
    build_index,
    compute_source_hashes,
    ensure_compatible,
    is_index_stale,
    load_index,
)
from src.core.config import Settings
from src.core.errors import BankValidationError, IndexIntegrityError, IndexMismatchError
from src.knowledge import sources as knowledge_sources
from src.knowledge.notes_markdown import NoteSegment
from src.knowledge.sources import NoteSource
from src.knowledge.tokenizer import TOKENIZER_ID


def _make_fake_note_source(page_count: int = 2) -> NoteSource:
    """Tạo NoteSource giả nhỏ gọn (text_layer) để test dựng index không cần dữ liệu thật."""
    return NoteSource(
        slug="fake_rag_notes",
        pdf_name="Fake_RAG_Notes.pdf",
        page_count=page_count,
        language="en",
        image_dir=None,
        expected_questions=None,
        numbered=False,
        default_topic="GenAI_RAG_Agents",
    )


def _patch_note_sources(monkeypatch: pytest.MonkeyPatch, fake_source: NoteSource) -> None:
    """Ghi đè NOTE_SOURCES bằng nguồn giả trong phạm vi từng test."""
    fake_tuple = (fake_source,)
    monkeypatch.setattr(knowledge_sources, "NOTE_SOURCES", fake_tuple)
    monkeypatch.setattr(bank_index, "NOTE_SOURCES", fake_tuple, raising=False)


def _write_sample_concepts(path: Path) -> None:
    """Ghi 2 câu concept giả có đủ key, trap và core_technical_truth vào file JSON."""
    payload = {
        "schema_version": 1,
        "questions": [
            {
                "id": "ml_leak_01",
                "topic": "ML_Fundamentals",
                "difficulty_tier": "fundamental",
                "question": "Data leakage xảy ra khi nào?",
                "core_technical_truth": "TRUTH_SECRET_ALPHA dùng cho chấm điểm nội bộ.",
                "must_have_keys": [
                    {"key": "KEY_SECRET_SPLIT fit scaler trên tập train.", "points": 5.0},
                    {"key": "KEY_SECRET_EVAL làm sai lệch điểm đánh giá.", "points": 5.0},
                ],
                "red_flags": [
                    {
                        "trap": "TRAP_SECRET_NORMALIZE chuẩn hóa toàn bộ tập trước chia.",
                        "penalty": 3.0,
                        "critical": True,
                    }
                ],
                "review_status": "draft",
                "reviewed_by": None,
                "reviewed_at": None,
                "source": None,
            },
            {
                "id": "dl_norm_02",
                "topic": "DL_PyTorch",
                "difficulty_tier": "advanced",
                "question": "BatchNorm khác LayerNorm ở điểm nào?",
                "core_technical_truth": "TRUTH_SECRET_BETA khác trục chuẩn hóa thống kê.",
                "must_have_keys": [
                    {"key": "BatchNorm chuẩn hóa theo chiều batch.", "points": 5.0},
                    {"key": "LayerNorm chuẩn hóa theo chiều đặc trưng từng mẫu.", "points": 5.0},
                ],
                "red_flags": [
                    {
                        "trap": "TRAP_SECRET_SAME hai lớp chuẩn hóa giống hệt nhau.",
                        "penalty": 2.0,
                        "critical": False,
                    }
                ],
                "review_status": "draft",
                "reviewed_by": None,
                "reviewed_at": None,
                "source": None,
            },
        ],
    }
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")


def _write_sample_markdown_pages(
    ocr_dir: Path,
    slug: str,
    *,
    duplicate_qa: bool = False,
    newline: str = "\n",
) -> None:
    """Ghi 2 trang markdown giả vào ocr_dir/<slug>/."""
    page1 = (
        "<!-- source_pdf: Fake_RAG_Notes.pdf | source_image: text_layer | page: 1 -->\n"
        "## 1. Retrieval Overview\n"
        "### Q?: What is hybrid retrieval?\n"
        "A: Hybrid retrieval merges dense vector similarity with BM25 lexical matching.\n"
    )
    if duplicate_qa:
        page2 = (
            "<!-- source_pdf: Fake_RAG_Notes.pdf | source_image: text_layer | page: 2 -->\n"
            "### Q?: What is hybrid retrieval?\n"
            "A: Hybrid retrieval merges dense vector similarity with BM25 lexical matching.\n"
        )
    else:
        page2 = (
            "<!-- source_pdf: Fake_RAG_Notes.pdf | source_image: text_layer | page: 2 -->\n"
            "### Q?: Why use a cross-encoder reranker?\n"
            "A: A cross-encoder scores query-document pairs jointly for higher top-k precision.\n"
        )

    target_dir = ocr_dir / slug
    target_dir.mkdir(parents=True, exist_ok=True)
    (target_dir / "page_01.md").write_bytes(page1.replace("\n", newline).encode("utf-8"))
    (target_dir / "page_02.md").write_bytes(page2.replace("\n", newline).encode("utf-8"))


def _make_settings(tmp_path: Path) -> Settings:
    """Tạo Settings trỏ toàn bộ dữ liệu và vector_db vào tmp_path."""
    return Settings(
        _env_file=None,
        data_dir=tmp_path,
        interview_bank_dir=tmp_path / "interview_bank",
        vector_db_dir=tmp_path / "vector_db",
        embedding_provider="fake",
    )


def test_build_index_writes_four_files_and_protects_embed_and_bm25_text(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Dựng index từ 2 concept và 2 trang markdown ghi đủ 4 file; không đưa trap/truth vào text."""
    fake_source = _make_fake_note_source(page_count=2)
    _patch_note_sources(monkeypatch, fake_source)

    settings = _make_settings(tmp_path)
    _write_sample_concepts(settings.concept_questions_path)
    _write_sample_markdown_pages(settings.ocr_markdown_dir, fake_source.slug)

    embedder = FakeEmbeddingClient(dimension=64)
    manifest = build_index(settings, embedder)

    out_dir = settings.vector_db_dir
    for name in ("embeddings.npy", "chunks.json", "bm25_tokens.json", "manifest.json"):
        assert (out_dir / name).is_file()

    embeddings = np.load(out_dir / "embeddings.npy", allow_pickle=False)
    chunks_raw = json.loads((out_dir / "chunks.json").read_text(encoding="utf-8"))
    tokens_raw = json.loads((out_dir / "bm25_tokens.json").read_text(encoding="utf-8"))

    assert manifest.embedding_provider == "fake"
    assert manifest.tokenizer_id == TOKENIZER_ID
    assert manifest.num_chunks == embeddings.shape[0] == len(chunks_raw) == len(tokens_raw)
    assert manifest.num_chunks >= 4
    assert embeddings.dtype == np.float32
    assert embeddings.shape[1] == 64

    loaded = load_index(out_dir)
    concept_chunks = {c.chunk_id: c for c in loaded.chunks if c.kind == "concept_question"}
    assert "cq:ml_leak_01" in concept_chunks

    chunk = concept_chunks["cq:ml_leak_01"]
    assert "ML_Fundamentals" in chunk.embed_text
    assert "Data leakage xảy ra khi nào?" in chunk.embed_text
    assert "KEY_SECRET_SPLIT" not in chunk.embed_text
    assert "TRAP_SECRET_NORMALIZE" not in chunk.embed_text
    assert "TRUTH_SECRET_ALPHA" not in chunk.embed_text

    assert "TRAP_SECRET_NORMALIZE" not in chunk.bm25_text
    assert "TRUTH_SECRET_ALPHA" not in chunk.bm25_text


def test_build_index_drops_duplicate_note_qa_in_same_source(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Hai mẩu note_qa trùng nhau trong cùng nguồn chỉ giữ lại 1 và ghi dropped_duplicates == 1."""
    fake_source = _make_fake_note_source(page_count=2)
    _patch_note_sources(monkeypatch, fake_source)

    settings = _make_settings(tmp_path)
    _write_sample_markdown_pages(settings.ocr_markdown_dir, fake_source.slug, duplicate_qa=True)

    manifest = build_index(settings, FakeEmbeddingClient(dimension=64))

    assert manifest.dropped_duplicates == 1
    assert manifest.counts_by_kind.get("note_qa", 0) == 1


def test_build_index_is_byte_deterministic(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Dựng index hai lần trên cùng đầu vào sinh file chunks/tokens/embeddings giống từng byte."""
    fake_source = _make_fake_note_source(page_count=2)
    _patch_note_sources(monkeypatch, fake_source)

    settings = _make_settings(tmp_path)
    _write_sample_concepts(settings.concept_questions_path)
    _write_sample_markdown_pages(settings.ocr_markdown_dir, fake_source.slug)

    out1 = tmp_path / "idx_run_1"
    out2 = tmp_path / "idx_run_2"
    embedder = FakeEmbeddingClient(dimension=64)

    build_index(settings, embedder, out_dir=out1)
    build_index(settings, embedder, out_dir=out2)

    for filename in ("chunks.json", "bm25_tokens.json", "embeddings.npy"):
        assert (out1 / filename).read_bytes() == (out2 / filename).read_bytes()


def test_load_index_detects_tampering_missing_file_and_object_dtype(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """load_index bắt sửa 1 byte, thiếu file và chặn mảng dtype=object (allow_pickle=False)."""
    fake_source = _make_fake_note_source(page_count=2)
    _patch_note_sources(monkeypatch, fake_source)

    settings = _make_settings(tmp_path)
    _write_sample_concepts(settings.concept_questions_path)
    _write_sample_markdown_pages(settings.ocr_markdown_dir, fake_source.slug)

    out_dir = settings.vector_db_dir
    build_index(settings, FakeEmbeddingClient(dimension=64))

    loaded = load_index(out_dir)
    assert loaded.manifest.num_chunks == len(loaded.chunks)

    # 1. Sửa 1 byte trong chunks.json -> IndexIntegrityError
    chunks_path = out_dir / "chunks.json"
    original_chunks = chunks_path.read_bytes()
    chunks_path.write_bytes(original_chunks + b" ")
    with pytest.raises(IndexIntegrityError):
        load_index(out_dir)
    chunks_path.write_bytes(original_chunks)

    # 2. Xóa bm25_tokens.json -> IndexIntegrityError
    tokens_path = out_dir / "bm25_tokens.json"
    original_tokens = tokens_path.read_bytes()
    tokens_path.unlink()
    with pytest.raises(IndexIntegrityError):
        load_index(out_dir)
    tokens_path.write_bytes(original_tokens)

    # 3. Thay embeddings.npy bằng dtype=object và cập nhật hash để chạm đúng allow_pickle=False
    emb_path = out_dir / "embeddings.npy"
    np.save(emb_path, np.array([{"malicious": True}], dtype=object), allow_pickle=True)
    manifest_path = out_dir / "manifest.json"
    manifest_data = json.loads(manifest_path.read_text(encoding="utf-8"))
    manifest_data["file_hashes"]["embeddings.npy"] = hashlib.sha256(
        emb_path.read_bytes()
    ).hexdigest()
    manifest_path.write_text(json.dumps(manifest_data), encoding="utf-8")

    with pytest.raises(IndexIntegrityError):
        load_index(out_dir)


def test_ensure_compatible_checks_provider_model_dim_and_tokenizer(tmp_path: Path) -> None:
    """ensure_compatible đạt khi khớp hết và báo IndexMismatchError khi lệch bất kỳ thông số."""
    settings = _make_settings(tmp_path)
    _write_sample_concepts(settings.concept_questions_path)
    embedder = FakeEmbeddingClient(dimension=64)
    manifest = build_index(settings, embedder, include_notes=False)

    ensure_compatible(
        manifest,
        provider=embedder.provider,
        model=embedder.model_id,
        dim=embedder.dimension,
        tokenizer_id=TOKENIZER_ID,
    )

    with pytest.raises(IndexMismatchError):
        ensure_compatible(
            manifest,
            provider="fastembed",
            model=embedder.model_id,
            dim=embedder.dimension,
            tokenizer_id=TOKENIZER_ID,
        )

    with pytest.raises(IndexMismatchError):
        ensure_compatible(
            manifest,
            provider=embedder.provider,
            model="other-model",
            dim=embedder.dimension,
            tokenizer_id=TOKENIZER_ID,
        )

    with pytest.raises(IndexMismatchError):
        ensure_compatible(
            manifest,
            provider=embedder.provider,
            model=embedder.model_id,
            dim=128,
            tokenizer_id=TOKENIZER_ID,
        )

    with pytest.raises(IndexMismatchError):
        ensure_compatible(
            manifest,
            provider=embedder.provider,
            model=embedder.model_id,
            dim=embedder.dimension,
            tokenizer_id="other_tokenizer_v2",
        )


def test_build_index_handles_missing_concepts_missing_notes_and_both_empty(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Thiếu concept chỉ dựng notes; thiếu ocr_dir chỉ dựng concept; thiếu cả hai ra 0 mẩu."""
    fake_source = _make_fake_note_source(page_count=2)
    _patch_note_sources(monkeypatch, fake_source)
    embedder = FakeEmbeddingClient(dimension=32)

    # Chỉ có notes (không có concept_questions.json)
    notes_only_settings = _make_settings(tmp_path / "case_notes")
    _write_sample_markdown_pages(notes_only_settings.ocr_markdown_dir, fake_source.slug)
    m_notes = build_index(notes_only_settings, embedder, include_notes=True)
    assert m_notes.counts_by_kind.get("concept_question", 0) == 0
    assert m_notes.num_chunks >= 2

    # Chỉ có concept (không có ocr_dir dù include_notes=True)
    concepts_only_settings = _make_settings(tmp_path / "case_concepts")
    _write_sample_concepts(concepts_only_settings.concept_questions_path)
    m_concepts = build_index(concepts_only_settings, embedder, include_notes=True)
    assert m_concepts.counts_by_kind.get("concept_question", 0) == 2
    assert m_concepts.num_chunks == 2

    # Cả hai đều không tồn tại -> 0 mẩu, embeddings shape (0, 32)
    empty_settings = _make_settings(tmp_path / "case_empty")
    m_empty = build_index(empty_settings, embedder, include_notes=True)
    assert m_empty.num_chunks == 0
    empty_emb = np.load(empty_settings.vector_db_dir / "embeddings.npy", allow_pickle=False)
    assert empty_emb.shape == (0, 32)


def test_build_index_atomic_write_preserves_previous_index_on_validation_error(
    tmp_path: Path,
) -> None:
    """Concept JSON lỗi ném BankValidationError và giữ nguyên thư mục index hợp lệ trước đó."""
    settings = _make_settings(tmp_path)
    _write_sample_concepts(settings.concept_questions_path)
    embedder = FakeEmbeddingClient(dimension=64)

    build_index(settings, embedder, include_notes=False)
    original_manifest = (settings.vector_db_dir / "manifest.json").read_bytes()

    # Làm hỏng concept_questions.json (tổng điểm sai)
    settings.concept_questions_path.write_text(
        json.dumps(
            {
                "schema_version": 1,
                "questions": [
                    {
                        "id": "broken_q",
                        "topic": "ML_Fundamentals",
                        "difficulty_tier": "fundamental",
                        "question": "Câu hỏi có tổng điểm không hợp lệ?",
                        "must_have_keys": [{"key": "Chỉ có 3 điểm.", "points": 3.0}],
                        "red_flags": [],
                        "review_status": "draft",
                    }
                ],
            }
        ),
        encoding="utf-8",
    )

    with pytest.raises(BankValidationError):
        build_index(settings, embedder, include_notes=False)

    assert (settings.vector_db_dir / "manifest.json").read_bytes() == original_manifest
    leftover_tmps = list(settings.vector_db_dir.parent.glob("vector_db.tmp-*"))
    assert leftover_tmps == []


def test_is_index_stale_and_crlf_hash_invariance(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """is_index_stale đổi sang True khi sửa markdown và không đổi khi chỉ chuyển LF sang CRLF."""
    fake_source = _make_fake_note_source(page_count=2)
    _patch_note_sources(monkeypatch, fake_source)

    settings = _make_settings(tmp_path)
    _write_sample_concepts(settings.concept_questions_path)
    _write_sample_markdown_pages(settings.ocr_markdown_dir, fake_source.slug, newline="\n")

    manifest = build_index(settings, FakeEmbeddingClient(dimension=64))
    assert is_index_stale(manifest, settings) is False

    # Đổi sang CRLF với cùng nội dung -> hash chuẩn hóa không đổi -> chưa cũ
    hashes_lf = compute_source_hashes(settings.concept_questions_path, settings.ocr_markdown_dir)
    _write_sample_markdown_pages(settings.ocr_markdown_dir, fake_source.slug, newline="\r\n")
    hashes_crlf = compute_source_hashes(settings.concept_questions_path, settings.ocr_markdown_dir)
    assert hashes_lf == hashes_crlf
    assert is_index_stale(manifest, settings) is False

    # Sửa nội dung một file markdown -> trở thành cũ
    page1_path = settings.ocr_markdown_dir / fake_source.slug / "page_01.md"
    page1_path.write_text(
        page1_path.read_text(encoding="utf-8") + "\nDòng bổ sung mới.\n",
        encoding="utf-8",
    )
    assert is_index_stale(manifest, settings) is True


def test_build_index_restores_previous_index_when_swap_rename_fails(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Mục 3: lỗi khi đổi tên thư mục tạm vào đích vẫn khôi phục nguyên vẹn index cũ."""
    settings = _make_settings(tmp_path)
    _write_sample_concepts(settings.concept_questions_path)
    embedder = FakeEmbeddingClient(dimension=64)

    build_index(settings, embedder, include_notes=False)
    out_dir = settings.vector_db_dir
    names = ("embeddings.npy", "chunks.json", "bm25_tokens.json", "manifest.json")
    original_bytes = {name: (out_dir / name).read_bytes() for name in names}

    real_rename = Path.rename

    def _fail_tmp_to_target(self: Path, target: Path) -> Path:
        if self.name.startswith(f"{out_dir.name}.tmp-") and target == out_dir:
            raise PermissionError("Giả lập lỗi khóa thư mục khi đổi tên")
        return real_rename(self, target)

    monkeypatch.setattr(Path, "rename", _fail_tmp_to_target)

    with pytest.raises(PermissionError):
        build_index(settings, embedder, include_notes=False)

    monkeypatch.undo()
    assert out_dir.is_dir()
    for name, expected in original_bytes.items():
        assert (out_dir / name).read_bytes() == expected
    loaded = load_index(out_dir)
    assert loaded.manifest.num_chunks == 2
    assert list(out_dir.parent.glob(f"{out_dir.name}.tmp-*")) == []
    assert list(out_dir.parent.glob(f"{out_dir.name}.bak-*")) == []


def test_load_index_and_ensure_compatible_reject_corrupt_types_nonfinite_oserror_and_version(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Mục 9: mọi lỗi đọc/parse/kiểu/NaN/Inf/schema_version đều ném đúng lỗi toàn vẹn."""
    settings = _make_settings(tmp_path)
    _write_sample_concepts(settings.concept_questions_path)
    embedder = FakeEmbeddingClient(dimension=64)

    manifest = build_index(settings, embedder, include_notes=False)
    out_dir = settings.vector_db_dir
    names = ("embeddings.npy", "chunks.json", "bm25_tokens.json", "manifest.json")
    originals = {name: (out_dir / name).read_bytes() for name in names}

    def restore() -> None:
        for name, data in originals.items():
            (out_dir / name).write_bytes(data)

    def update_hash(filename: str) -> None:
        manifest_path = out_dir / "manifest.json"
        data = json.loads(manifest_path.read_text(encoding="utf-8"))
        digest = hashlib.sha256((out_dir / filename).read_bytes()).hexdigest()
        data["file_hashes"][filename] = digest
        manifest_path.write_text(json.dumps(data), encoding="utf-8")

    # 1. manifest.json sai JSON -> IndexIntegrityError
    (out_dir / "manifest.json").write_text("{broken", encoding="utf-8")
    with pytest.raises(IndexIntegrityError):
        load_index(out_dir)
    restore()

    # 2. manifest.schema_version khác INDEX_SCHEMA_VERSION -> IndexIntegrityError & Mismatch
    bad_manifest = json.loads((out_dir / "manifest.json").read_text(encoding="utf-8"))
    bad_manifest["schema_version"] = 99
    (out_dir / "manifest.json").write_text(json.dumps(bad_manifest), encoding="utf-8")
    with pytest.raises(IndexIntegrityError):
        load_index(out_dir)
    with pytest.raises(IndexMismatchError):
        ensure_compatible(
            manifest.model_copy(update={"schema_version": 99}),
            provider=embedder.provider,
            model=embedder.model_id,
            dim=embedder.dimension,
            tokenizer_id=TOKENIZER_ID,
        )
    restore()

    # 3. chunks.json không phải list và phần tử sai schema -> IndexIntegrityError
    for bad_chunks in ('{"not": "list"}', '[{"bad": 1}]'):
        (out_dir / "chunks.json").write_text(bad_chunks, encoding="utf-8")
        update_hash("chunks.json")
        with pytest.raises(IndexIntegrityError):
            load_index(out_dir)
        restore()

    # 4. bm25_tokens.json không phải list hoặc phần tử không phải list[str] -> IndexIntegrityError
    for bad_tokens in ('{"not": "list"}', '[[123], ["ok"]]', '["not_a_row", "x"]'):
        (out_dir / "bm25_tokens.json").write_text(bad_tokens, encoding="utf-8")
        update_hash("bm25_tokens.json")
        with pytest.raises(IndexIntegrityError):
            load_index(out_dir)
        restore()

    # 5. embeddings.npy chứa NaN hoặc Inf -> IndexIntegrityError
    for bad_value in (np.nan, np.inf):
        matrix = np.zeros((manifest.num_chunks, embedder.dimension), dtype=np.float32)
        matrix[0, 0] = bad_value
        np.save(out_dir / "embeddings.npy", matrix, allow_pickle=False)
        update_hash("embeddings.npy")
        with pytest.raises(IndexIntegrityError):
            load_index(out_dir)
        restore()

    # 6. OSError khi đọc manifest.json -> IndexIntegrityError
    real_read_text = Path.read_text

    def _fail_manifest_read(self: Path, *args: object, **kwargs: object) -> str:
        if self == out_dir / "manifest.json":
            raise OSError("Giả lập lỗi đọc đĩa")
        return real_read_text(self, *args, **kwargs)  # type: ignore[arg-type]

    monkeypatch.setattr(Path, "read_text", _fail_manifest_read)
    with pytest.raises(IndexIntegrityError):
        load_index(out_dir)


def test_build_chunks_deduplicates_identical_chapter_and_section_titles(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Mục 19: chapter_title == section_title thì không lặp tiêu đề trong embed_text."""
    fake_source = _make_fake_note_source(page_count=2)
    _patch_note_sources(monkeypatch, fake_source)

    same_title_seg = NoteSegment(
        kind="section",
        source_slug=fake_source.slug,
        pages=[1],
        chapter_title="1. Retrieval Overview",
        section_title="1. Retrieval Overview",
        question_label=None,
        question=None,
        body="Hybrid retrieval merges dense vector embeddings with BM25 lexical matching.",
    )
    diff_title_seg = NoteSegment(
        kind="section",
        source_slug=fake_source.slug,
        pages=[2],
        chapter_title="1. Retrieval Overview",
        section_title="Interview Cheatsheet",
        question_label=None,
        question=None,
        body="Always verify retrieval recall before tuning prompt templates.",
    )

    chunks, _ = build_chunks(None, [same_title_seg, diff_title_seg], dedup_ratio=0.9)

    assert chunks[0].embed_text.startswith("1. Retrieval Overview: ")
    assert "1. Retrieval Overview / 1. Retrieval Overview" not in chunks[0].embed_text
    assert chunks[1].embed_text.startswith("1. Retrieval Overview / Interview Cheatsheet: ")
