"""Dựng và nạp index RAG (embedding `.npy` + token BM25 JSON + manifest) cho kho tri thức.

Thuộc vùng Agent 1: chunk của câu hỏi khái niệm chứa nguyên bản ghi (keys/traps/truth) nên
chỉ `evaluator` được nạp index. `embed_text` và `bm25_text` không chứa trap hay truth.
Không dùng pickle; log chỉ ghi số lượng và thời gian.
"""

import hashlib
import json
import logging
import shutil
import tempfile
import time
from collections import Counter
from datetime import UTC, datetime
from difflib import SequenceMatcher
from pathlib import Path
from typing import Final, Literal

import numpy as np
from numpy.typing import NDArray
from pydantic import BaseModel, ConfigDict, ValidationError

from src.agent1_evaluator.bank_validation import load_concept_bank, validate_concept_bank
from src.core.config import Settings
from src.core.errors import BankValidationError, IndexIntegrityError, IndexMismatchError
from src.knowledge.notes_markdown import (
    NoteSegment,
    check_source,
    load_source_pages,
    segment_source,
)
from src.knowledge.sources import NOTE_SOURCES, NoteSource, get_source_by_pdf
from src.knowledge.tokenizer import TOKENIZER_ID, tokenize
from src.ports.embedding import EmbeddingClient
from src.schemas.public import DifficultyTier, ReviewStatus, Topic
from src.schemas.sealed import ConceptQuestion, ConceptQuestionBank

logger = logging.getLogger(__name__)

INDEX_SCHEMA_VERSION: Final = 1

EMBEDDINGS_FILE: Final = "embeddings.npy"
CHUNKS_FILE: Final = "chunks.json"
BM25_FILE: Final = "bm25_tokens.json"
MANIFEST_FILE: Final = "manifest.json"
_HASHED_FILES: Final = (EMBEDDINGS_FILE, CHUNKS_FILE, BM25_FILE)
_CONCEPT_HASH_KEY: Final = "concept_questions.json"
_OCR_HASH_PREFIX: Final = "ocr_markdown/"


class ChunkSource(BaseModel):
    """Nguồn gốc của một mẩu."""

    model_config = ConfigDict(extra="forbid")

    file: str | None
    source_slug: str | None
    pages: list[int]


class BankChunk(BaseModel):
    """Một mẩu trong index."""

    model_config = ConfigDict(extra="forbid")

    chunk_id: str
    kind: Literal["concept_question", "note_qa", "note_section"]
    embed_text: str
    bm25_text: str
    topic: Topic | None
    difficulty_tier: DifficultyTier | None
    review_status: ReviewStatus | None
    source: ChunkSource
    chapter_title: str | None
    section_title: str | None
    question: str | None
    body: str | None
    concept: ConceptQuestion | None = None  # chỉ có ở kind="concept_question"


class IndexManifest(BaseModel):
    """Thông tin mô tả index, dùng để kiểm tra tương thích và toàn vẹn."""

    model_config = ConfigDict(extra="forbid")

    schema_version: int
    created_at: datetime
    embedding_provider: str
    embedding_model: str
    embedding_dim: int
    normalized: bool
    tokenizer_id: str
    num_chunks: int
    counts_by_kind: dict[str, int]
    dropped_duplicates: int
    source_hashes: dict[str, str]
    file_hashes: dict[str, str]


class LoadedIndex(BaseModel):
    """Index đã nạp vào bộ nhớ."""

    model_config = ConfigDict(arbitrary_types_allowed=True)

    manifest: IndexManifest
    chunks: list[BankChunk]
    embeddings: NDArray[np.float32]
    bm25_tokens: list[list[str]]


# --------------------------------------------------------------------------------------
# Băm nguồn
# --------------------------------------------------------------------------------------


def _hash_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _normalized_file_text(path: Path) -> str:
    """Đọc file text và chuẩn hóa xuống dòng để Windows và Linux cho cùng hash."""
    return path.read_bytes().decode("utf-8").replace("\r\n", "\n").replace("\r", "\n")


def _hash_dir(directory: Path) -> str:
    digest = hashlib.sha256()
    for path in sorted(directory.glob("*.md"), key=lambda p: p.name):
        digest.update(path.name.encode("utf-8"))
        digest.update(b"\0")
        digest.update(_normalized_file_text(path).encode("utf-8"))
        digest.update(b"\0")
    return digest.hexdigest()


def compute_source_hashes(concept_path: Path | None, ocr_dir: Path | None) -> dict[str, str]:
    """Băm nội dung các nguồn: `concept_questions.json` và từng thư mục `ocr_markdown/<slug>`."""
    hashes: dict[str, str] = {}
    if concept_path is not None and concept_path.is_file():
        hashes[_CONCEPT_HASH_KEY] = _hash_text(_normalized_file_text(concept_path))
    if ocr_dir is not None and ocr_dir.is_dir():
        for source in NOTE_SOURCES:
            source_dir = ocr_dir / source.slug
            if source_dir.is_dir():
                hashes[f"{_OCR_HASH_PREFIX}{source.slug}"] = _hash_dir(source_dir)
    return hashes


# --------------------------------------------------------------------------------------
# Cắt mẩu
# --------------------------------------------------------------------------------------


def _concept_chunk(question: ConceptQuestion) -> BankChunk:
    """Mẩu cho một câu hỏi khái niệm; embed/bm25 không chứa trap và truth."""
    source = question.source
    source_info = get_source_by_pdf(source.file) if source else None
    keys = " ".join(item.key for item in question.must_have_keys)
    return BankChunk(
        chunk_id=f"cq:{question.id}",
        kind="concept_question",
        embed_text=f"{question.topic}: {question.question}",
        bm25_text=f"{question.question} {keys}",
        topic=question.topic,
        difficulty_tier=question.difficulty_tier,
        review_status=question.review_status,
        source=ChunkSource(
            file=source.file if source else None,
            source_slug=source_info.slug if source_info else None,
            pages=[source.page] if source else [],
        ),
        chapter_title=None,
        section_title=None,
        question=question.question,
        body=None,
        concept=question,
    )


def _segment_chunk(
    segment: NoteSegment, source: NoteSource, order: int, *, max_embed_chars: int = 400
) -> BankChunk:
    first_page = segment.pages[0] if segment.pages else 0
    chapter = segment.chapter_title
    if segment.kind == "qa":
        question = segment.question or ""
        embed_text = f"{chapter}: {question}" if chapter else question
        return BankChunk(
            chunk_id=f"md:{segment.source_slug}:p{first_page}:q{order}",
            kind="note_qa",
            embed_text=embed_text,
            bm25_text=f"{question} {segment.body}".strip(),
            topic=source.default_topic,
            difficulty_tier=None,
            review_status=None,
            source=ChunkSource(
                file=source.pdf_name, source_slug=source.slug, pages=list(segment.pages)
            ),
            chapter_title=chapter,
            section_title=segment.section_title,
            question=question,
            body=segment.body,
        )
    title_parts = (
        [chapter] if chapter == segment.section_title else [chapter, segment.section_title]
    )
    titles = " / ".join(part for part in title_parts if part)
    head = segment.body[:max_embed_chars]
    return BankChunk(
        chunk_id=f"md:{segment.source_slug}:p{first_page}:s{order}",
        kind="note_section",
        embed_text=f"{titles}: {head}" if titles else head,
        bm25_text=segment.body,
        topic=source.default_topic,
        difficulty_tier=None,
        review_status=None,
        source=ChunkSource(
            file=source.pdf_name, source_slug=source.slug, pages=list(segment.pages)
        ),
        chapter_title=chapter,
        section_title=segment.section_title,
        question=None,
        body=segment.body,
    )


def _normalize_for_dedup(segment: NoteSegment) -> str:
    return " ".join(f"{segment.question or ''} {segment.body}".casefold().split())


def _dedup_qa(segments: list[NoteSegment], dedup_ratio: float) -> tuple[list[NoteSegment], int]:
    """Bỏ mẩu qa gần trùng một mẩu đứng trước trong cùng nguồn."""
    kept: list[NoteSegment] = []
    kept_texts: list[str] = []
    dropped = 0
    for segment in segments:
        if segment.kind != "qa":
            kept.append(segment)
            continue
        text = _normalize_for_dedup(segment)
        duplicate = False
        for earlier in kept_texts:
            matcher = SequenceMatcher(None, text, earlier, autojunk=False)
            if (
                matcher.real_quick_ratio() >= dedup_ratio
                and matcher.quick_ratio() >= dedup_ratio
                and matcher.ratio() >= dedup_ratio
            ):
                duplicate = True
                break
        if duplicate:
            dropped += 1
            continue
        kept.append(segment)
        kept_texts.append(text)
    return kept, dropped


def build_chunks(
    concepts: ConceptQuestionBank | None,
    segments: list[NoteSegment],
    *,
    dedup_ratio: float,
) -> tuple[list[BankChunk], int]:
    """Dựng danh sách mẩu: concept theo id, rồi notes theo thứ tự nguồn/trang/dòng.

    `segments` phải được sắp theo thứ tự registry; lọc trùng chỉ áp dụng trong từng nguồn.
    """
    chunks: list[BankChunk] = []
    if concepts is not None:
        chunks.extend(_concept_chunk(q) for q in sorted(concepts.questions, key=lambda q: q.id))

    dropped_total = 0
    by_slug: dict[str, list[NoteSegment]] = {}
    for segment in segments:
        by_slug.setdefault(segment.source_slug, []).append(segment)
    registry = {source.slug: source for source in NOTE_SOURCES}
    for slug, slug_segments in by_slug.items():
        source = registry.get(slug)
        if source is None:
            raise BankValidationError(f"Mẩu thuộc nguồn không có trong registry: '{slug}'.")
        kept, dropped = _dedup_qa(slug_segments, dedup_ratio)
        dropped_total += dropped
        for order, segment in enumerate(kept, start=1):
            chunks.append(_segment_chunk(segment, source, order))

    ids = [chunk.chunk_id for chunk in chunks]
    if len(ids) != len(set(ids)):
        duplicated = [cid for cid, count in Counter(ids).items() if count > 1]
        raise BankValidationError(f"chunk_id bị trùng: {', '.join(duplicated[:5])}.")
    return chunks, dropped_total


# --------------------------------------------------------------------------------------
# Dựng index
# --------------------------------------------------------------------------------------


def _load_concepts(settings: Settings) -> ConceptQuestionBank | None:
    path = settings.concept_questions_path
    if not path.is_file():
        logger.warning("Không có concept_questions.json, bỏ qua phần câu hỏi khái niệm")
        return None
    bank = load_concept_bank(path)
    issues = validate_concept_bank(bank, ocr_dir=settings.ocr_markdown_dir)
    errors = [issue for issue in issues if issue.level == "error"]
    if errors:
        details = "; ".join(f"[{e.item_id or '-'}] {e.message}" for e in errors[:10])
        raise BankValidationError(f"concept_questions.json có {len(errors)} lỗi: {details}")
    return bank


def _load_segments(settings: Settings) -> list[NoteSegment]:
    ocr_dir = settings.ocr_markdown_dir
    if not ocr_dir.is_dir():
        logger.warning("Không có thư mục ocr_markdown, bỏ qua phần ghi chú")
        return []
    segments: list[NoteSegment] = []
    for source in NOTE_SOURCES:
        result = check_source(ocr_dir, settings.source_images_dir, source)
        errors = [issue for issue in result.issues if issue.level == "error"]
        if errors:
            details = "; ".join(f"p{e.page or '-'}: {e.message}" for e in errors[:10])
            raise BankValidationError(f"Markdown nguồn '{source.slug}' có lỗi: {details}")
        pages = load_source_pages(ocr_dir, source)
        segments.extend(
            segment_source(
                pages,
                source,
                min_section_chars=settings.rag_section_min_chars,
                max_section_chars=settings.rag_section_max_chars,
            )
        )
    return segments


def _embed_all(
    embedder: EmbeddingClient, chunks: list[BankChunk], batch_size: int
) -> NDArray[np.float32]:
    if not chunks:
        return np.zeros((0, embedder.dimension), dtype=np.float32)
    parts: list[NDArray[np.float32]] = []
    for start in range(0, len(chunks), batch_size):
        batch = [chunk.embed_text for chunk in chunks[start : start + batch_size]]
        parts.append(embedder.embed_documents(batch))
    matrix = np.concatenate(parts, axis=0)
    if matrix.shape != (len(chunks), embedder.dimension) or matrix.dtype != np.float32:
        raise IndexIntegrityError("Embedding trả về sai shape hoặc dtype.")
    if not np.isfinite(matrix).all():
        raise IndexIntegrityError("Embedding chứa NaN hoặc vô cùng.")
    return matrix


def _write_json(path: Path, payload: object) -> None:
    path.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=False) + "\n",
        encoding="utf-8",
        newline="\n",
    )


def _sha256_file(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _write_index_dir(
    tmp_dir: Path,
    chunks: list[BankChunk],
    embeddings: NDArray[np.float32],
    tokens: list[list[str]],
    manifest_base: dict[str, object],
) -> IndexManifest:
    tmp_dir.mkdir(parents=True, exist_ok=True)
    np.save(tmp_dir / EMBEDDINGS_FILE, embeddings, allow_pickle=False)
    _write_json(tmp_dir / CHUNKS_FILE, [chunk.model_dump(mode="json") for chunk in chunks])
    _write_json(tmp_dir / BM25_FILE, tokens)
    file_hashes = {name: _sha256_file(tmp_dir / name) for name in _HASHED_FILES}
    manifest = IndexManifest.model_validate({**manifest_base, "file_hashes": file_hashes})
    _write_json(tmp_dir / MANIFEST_FILE, manifest.model_dump(mode="json"))
    return manifest


def _swap_into_place(tmp_dir: Path, target: Path) -> None:
    """Đưa thư mục tạm vào `target`; index cũ chỉ bị xóa sau khi index mới đã vào đúng chỗ."""
    backup: Path | None = None
    if target.exists():
        backup = Path(tempfile.mkdtemp(dir=target.parent, prefix=f"{target.name}.bak-"))
        backup.rmdir()
        target.rename(backup)
    try:
        tmp_dir.rename(target)
    except BaseException:
        if backup is not None and not target.exists():
            backup.rename(target)  # khôi phục index cũ
        raise
    if backup is not None:
        shutil.rmtree(backup, ignore_errors=True)


def build_index(
    settings: Settings,
    embedder: EmbeddingClient,
    *,
    include_notes: bool = True,
    out_dir: Path | None = None,
) -> IndexManifest:
    """Dựng index vào `out_dir` (mặc định `settings.vector_db_dir`), ghi nguyên tử."""
    started = time.perf_counter()
    target = out_dir if out_dir is not None else settings.vector_db_dir

    concepts = _load_concepts(settings)
    segments = _load_segments(settings) if include_notes else []
    chunks, dropped = build_chunks(concepts, segments, dedup_ratio=settings.rag_dedup_ratio)
    embeddings = _embed_all(embedder, chunks, settings.embedding_batch_size)
    tokens = [tokenize(chunk.bm25_text) for chunk in chunks]

    manifest_base: dict[str, object] = {
        "schema_version": INDEX_SCHEMA_VERSION,
        "created_at": datetime.now(UTC),
        "embedding_provider": embedder.provider,
        "embedding_model": embedder.model_id,
        "embedding_dim": embedder.dimension,
        "normalized": True,
        "tokenizer_id": TOKENIZER_ID,
        "num_chunks": len(chunks),
        "counts_by_kind": dict(Counter(chunk.kind for chunk in chunks)),
        "dropped_duplicates": dropped,
        "source_hashes": compute_source_hashes(
            settings.concept_questions_path if concepts is not None else None,
            settings.ocr_markdown_dir if include_notes else None,
        ),
    }

    target.parent.mkdir(parents=True, exist_ok=True)
    tmp_dir = Path(tempfile.mkdtemp(dir=target.parent, prefix=f"{target.name}.tmp-"))
    try:
        manifest = _write_index_dir(tmp_dir, chunks, embeddings, tokens, manifest_base)
        _swap_into_place(tmp_dir, target)
    except BaseException:
        shutil.rmtree(tmp_dir, ignore_errors=True)
        raise

    logger.info(
        "Đã dựng index: %d mẩu, bỏ %d mẩu trùng",
        manifest.num_chunks,
        dropped,
        extra={"latency_ms": int((time.perf_counter() - started) * 1000)},
    )
    return manifest


# --------------------------------------------------------------------------------------
# Nạp và kiểm tra
# --------------------------------------------------------------------------------------


def _read_json_list(path: Path) -> list[object]:
    """Đọc file JSON gốc là list; mọi lỗi đọc/parse/kiểu thành IndexIntegrityError."""
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise IndexIntegrityError(f"Không đọc được {path.name}.") from exc
    if not isinstance(data, list):
        raise IndexIntegrityError(f"{path.name} phải là một danh sách.")
    return data


def _check_manifest_files(index_dir: Path, manifest: IndexManifest) -> None:
    for name in _HASHED_FILES:
        path = index_dir / name
        if not path.is_file():
            raise IndexIntegrityError(f"Thiếu file index: {name}.")
        try:
            actual = _sha256_file(path)
        except OSError as exc:
            raise IndexIntegrityError(f"Không đọc được {name}.") from exc
        if manifest.file_hashes.get(name) != actual:
            raise IndexIntegrityError(f"Hash của {name} không khớp manifest.")


def load_index(index_dir: Path) -> LoadedIndex:
    """Nạp index; mọi lỗi thiếu file, sai hash, sai kiểu/shape/dtype đều là IndexIntegrityError."""
    manifest_path = index_dir / MANIFEST_FILE
    if not manifest_path.is_file():
        raise IndexIntegrityError("Thiếu manifest.json của index.")
    try:
        manifest = IndexManifest.model_validate_json(manifest_path.read_text(encoding="utf-8"))
    except (ValidationError, ValueError, OSError, TypeError) as exc:
        raise IndexIntegrityError("manifest.json không hợp lệ.") from exc
    if manifest.schema_version != INDEX_SCHEMA_VERSION:
        raise IndexIntegrityError("schema_version của index không được hỗ trợ.")
    _check_manifest_files(index_dir, manifest)

    try:
        embeddings = np.load(index_dir / EMBEDDINGS_FILE, allow_pickle=False)
        chunks = [
            BankChunk.model_validate(item) for item in _read_json_list(index_dir / CHUNKS_FILE)
        ]
        raw_tokens = _read_json_list(index_dir / BM25_FILE)
    except (ValueError, OSError, TypeError, ValidationError) as exc:
        raise IndexIntegrityError("Không nạp được nội dung index.") from exc
    if not all(
        isinstance(row, list) and all(isinstance(tok, str) for tok in row) for row in raw_tokens
    ):
        raise IndexIntegrityError("bm25_tokens.json phải là danh sách các danh sách chuỗi.")
    tokens = [[str(tok) for tok in row] for row in raw_tokens if isinstance(row, list)]

    expected_shape = (manifest.num_chunks, manifest.embedding_dim)
    if embeddings.dtype != np.float32 or embeddings.shape != expected_shape:
        raise IndexIntegrityError("embeddings.npy sai shape hoặc dtype.")
    if not np.isfinite(embeddings).all():
        raise IndexIntegrityError("embeddings.npy chứa NaN hoặc vô cùng.")
    if len(chunks) != manifest.num_chunks or len(tokens) != manifest.num_chunks:
        raise IndexIntegrityError("Số mẩu trong index không khớp manifest.")
    return LoadedIndex(manifest=manifest, chunks=chunks, embeddings=embeddings, bm25_tokens=tokens)


def ensure_compatible(
    manifest: IndexManifest, *, provider: str, model: str, dim: int, tokenizer_id: str
) -> None:
    """Báo IndexMismatchError nếu index được dựng bằng embedding hoặc tokenizer khác."""
    mismatches = [
        name
        for name, actual, wanted in (
            ("embedding_provider", manifest.embedding_provider, provider),
            ("embedding_model", manifest.embedding_model, model),
            ("embedding_dim", manifest.embedding_dim, dim),
            ("tokenizer_id", manifest.tokenizer_id, tokenizer_id),
            ("schema_version", manifest.schema_version, INDEX_SCHEMA_VERSION),
        )
        if actual != wanted
    ]
    if mismatches:
        raise IndexMismatchError(
            f"Index không tương thích với cấu hình hiện tại ở: {', '.join(mismatches)}. "
            "Hãy dựng lại index."
        )


def is_index_stale(
    manifest: IndexManifest, settings: Settings, *, include_notes: bool = True
) -> bool:
    """Index cũ khi nguồn đổi nội dung, hoặc khác phiên bản schema/tokenizer."""
    if manifest.schema_version != INDEX_SCHEMA_VERSION or manifest.tokenizer_id != TOKENIZER_ID:
        return True
    current = compute_source_hashes(
        settings.concept_questions_path,
        settings.ocr_markdown_dir if include_notes else None,
    )
    return current != manifest.source_hashes
