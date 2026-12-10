"""Tra kho RAG kết hợp dense (cosine) và BM25, gộp bằng RRF, cộng điểm mềm cho mẩu đúng topic.

Thuộc vùng Agent 1: `RetrievalHit.chunk` chứa nguyên `BankChunk`, gồm cả `ConceptQuestion`
với keys, traps, truth. Chỉ `src/agent1_evaluator/` và `src/worker/` được import module này;
tuyệt đối không đưa hit sang Agent 2 hay API. Log chỉ ghi số lượng và độ trễ, không ghi
text truy vấn, `chunk_id`, topic hay nội dung mẩu.
"""

import hashlib
import json
import logging
import math
import time
from collections.abc import Sequence

import numpy as np
from numpy.typing import NDArray
from pydantic import BaseModel, ConfigDict, Field
from rank_bm25 import BM25Okapi

from src.agent1_evaluator.bank_index import (
    INDEX_SCHEMA_VERSION,
    BankChunk,
    LoadedIndex,
    ensure_compatible,
    is_index_stale,
    load_index,
)
from src.agent1_evaluator.bank_index import MANIFEST_FILE as _MANIFEST_FILE
from src.core.config import Settings
from src.core.errors import ExternalProviderError, IndexIntegrityError, IndexMismatchError
from src.knowledge.tokenizer import TOKENIZER_ID, tokenize
from src.ports.embedding import EmbeddingClient
from src.schemas.public import PlanTopic

logger = logging.getLogger(__name__)

_OCR_HASH_PREFIX = "ocr_markdown/"
_SINGLE_REQUEST_ID = "_"


class _LuceneBM25(BM25Okapi):
    """BM25Okapi với IDF kiểu Lucene: `log(1 + (N - n + 0.5) / (n + 0.5))`.

    IDF gốc của `rank_bm25` là `log((N - n + 0.5) / (n + 0.5))`: cho điểm âm với kho 1 mẩu,
    bằng 0 với kho 2 mẩu hoặc từ có ở đúng N/2 mẩu, và nếu thay bằng epsilon thì xếp hạng không
    đơn điệu khi từ có ở hơn N/2 mẩu. Công thức Lucene luôn dương và giảm đơn điệu theo n, nên
    kho nhỏ (MVP chỉ 30-40 câu) vẫn có tín hiệu BM25 hợp lý. Giữ nguyên k1, b mặc định.
    """

    def _calc_idf(self, nd: dict[str, int]) -> None:
        total = self.corpus_size
        idf_sum = 0.0
        for word, freq in nd.items():
            idf = math.log(1.0 + (total - freq + 0.5) / (freq + 0.5))
            self.idf[word] = idf
            idf_sum += idf
        self.average_idf = idf_sum / len(self.idf) if self.idf else 0.0


class RetrievalRequest(BaseModel):
    """Một nhu cầu cần tra kho: 1..n truy vấn ngắn cùng chung topic ưu tiên."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    request_id: str = Field(min_length=1)  # ví dụ "R1", "P2", "S3"
    queries: list[str] = Field(min_length=1)
    topic: PlanTopic | None = None  # None hoặc "Other" = không ưu tiên topic nào


class RetrievalHit(BaseModel):
    """Một mẩu tìm được kèm điểm từng nhánh; RRF chỉ để xếp hạng, không phải độ liên quan."""

    model_config = ConfigDict(frozen=True)

    chunk: BankChunk
    rrf_score: float
    cosine: float  # cosine thô giữa truy vấn và mẩu (dùng cho ngưỡng tối thiểu sau này)
    dense_rank: int | None  # hạng 1-based trong nhánh dense, None nếu ngoài pool
    bm25_rank: int | None  # hạng 1-based trong nhánh BM25, None nếu ngoài pool hoặc điểm <= 0
    bm25_score: float
    query_indices: tuple[int, ...]  # chỉ số các truy vấn (trong request) đã trả về mẩu này


class _Candidate:
    """Kết quả trung gian của một mẩu cho một truy vấn (hoặc đã gộp nhiều truy vấn)."""

    __slots__ = (
        "bm25_rank",
        "bm25_score",
        "cosine",
        "dense_rank",
        "position",
        "query_indices",
        "rrf",
    )

    def __init__(
        self,
        position: int,
        rrf: float,
        cosine: float,
        dense_rank: int | None,
        bm25_rank: int | None,
        bm25_score: float,
        query_index: int,
    ) -> None:
        self.position = position
        self.rrf = rrf
        self.cosine = cosine
        self.dense_rank = dense_rank
        self.bm25_rank = bm25_rank
        self.bm25_score = bm25_score
        self.query_indices = [query_index]


def _sort_key(candidate: _Candidate) -> tuple[float, float, int]:
    """Khóa xếp hạng xác định: RRF giảm dần, cosine giảm dần, rồi vị trí trong index."""
    return (-candidate.rrf, -candidate.cosine, candidate.position)


def _rank_desc(values: NDArray[np.float32 | np.float64], positions: NDArray[np.intp]) -> NDArray:
    """Trả các vị trí trong `positions` xếp theo `values[positions]` giảm dần (ổn định)."""
    order = np.argsort(-values[positions], kind="stable")
    return positions[order]


class BankRetriever:
    """Tra kho hybrid; nạp index một lần, dựng BM25 một lần trên toàn kho.

    Hai nhánh dense và BM25 luôn xếp hạng trên toàn kho. Khi nhu cầu có topic, mẩu đúng topic được
    cộng `topic_boost_weight / (rrf_k + 1)` vào RRF (một lần cho mỗi truy vấn); mẩu khác topic và
    mẩu không có topic vẫn xuất hiện nên topic thưa hoặc rỗng tự lấp bằng kết quả toàn kho.
    """

    def __init__(
        self,
        index: LoadedIndex | None,
        embedder: EmbeddingClient,
        *,
        top_k: int = 5,
        rrf_k: int = 60,
        candidate_pool: int = 50,
        embed_batch_size: int = 32,
        topic_boost_weight: float = 1.0,
    ) -> None:
        if not math.isfinite(topic_boost_weight) or topic_boost_weight < 0:
            raise ValueError("topic_boost_weight phải là số hữu hạn, không âm.")
        for name, value in (
            ("top_k", top_k),
            ("rrf_k", rrf_k),
            ("candidate_pool", candidate_pool),
            ("embed_batch_size", embed_batch_size),
        ):
            if value < 1:
                raise ValueError(f"{name} phải lớn hơn hoặc bằng 1.")
        if index is not None:
            ensure_compatible(
                index.manifest,
                provider=embedder.provider,
                model=embedder.model_id,
                dim=embedder.dimension,
                tokenizer_id=TOKENIZER_ID,
            )
        self._index = index
        self._embedder = embedder
        self._top_k = top_k
        self._rrf_k = rrf_k
        self._candidate_pool = candidate_pool
        self._embed_batch_size = embed_batch_size
        self._topic_boost = topic_boost_weight / (rrf_k + 1)

        chunks = index.chunks if index is not None else []
        self._topics: list[str | None] = [chunk.topic for chunk in chunks]
        self._bm25: BM25Okapi | None = None
        if index is not None and chunks and any(index.bm25_tokens):
            # IDF tính trên cả kho một lần; topic chỉ ảnh hưởng điểm RRF sau đó.
            self._bm25 = _LuceneBM25(index.bm25_tokens)

    @property
    def is_empty(self) -> bool:
        """True khi không có mẩu nào để tra."""
        return self.num_chunks == 0

    @property
    def bank_version(self) -> str | None:
        """Phiên bản kho câu hỏi: ngày dựng index và 12 ký tự đầu của băm các nguồn.

        Dùng ghi vào báo cáo để biết kết quả chấm dựa trên bản kho nào. `None` khi chưa có index.
        """
        if self._index is None:
            return None
        manifest = self._index.manifest
        payload = json.dumps(
            {"sources": manifest.source_hashes, "files": manifest.file_hashes}, sort_keys=True
        )
        digest = hashlib.sha256(payload.encode("utf-8")).hexdigest()[:12]
        return f"rag-{manifest.created_at:%Y%m%d}-{digest}"

    @property
    def num_chunks(self) -> int:
        """Số mẩu trong kho đã nạp."""
        return len(self._index.chunks) if self._index is not None else 0

    def search(
        self, query: str, *, topic: PlanTopic | None = None, top_k: int | None = None
    ) -> list[RetrievalHit]:
        """Tra kho bằng một truy vấn."""
        request = RetrievalRequest(request_id=_SINGLE_REQUEST_ID, queries=[query], topic=topic)
        return self.search_many([request], top_k=top_k)[_SINGLE_REQUEST_ID]

    def search_many(
        self, requests: Sequence[RetrievalRequest], *, top_k: int | None = None
    ) -> dict[str, list[RetrievalHit]]:
        """Tra theo lô: gom truy vấn hợp lệ, embed theo lô, gộp kết quả theo từng nhu cầu."""
        started = time.perf_counter()
        ids = [request.request_id for request in requests]
        if len(ids) != len(set(ids)):
            raise ValueError("request_id bị trùng trong danh sách truy vấn.")
        limit = top_k if top_k is not None else self._top_k
        if limit < 1:
            raise ValueError("top_k phải lớn hơn hoặc bằng 1.")

        valid = [
            [(i, q.strip()) for i, q in enumerate(request.queries) if q.strip()]
            for request in requests
        ]
        num_queries = sum(len(items) for items in valid)
        results: dict[str, list[RetrievalHit]] = {request_id: [] for request_id in ids}

        if not self.is_empty and num_queries > 0:
            vectors = self._embed_queries([text for items in valid for _, text in items])
            cursor = 0
            for request, items in zip(requests, valid, strict=True):
                request_vectors = vectors[cursor : cursor + len(items)]
                cursor += len(items)
                results[request.request_id] = self._search_request(
                    request, items, request_vectors, limit
                )

        total_hits = sum(len(hits) for hits in results.values())
        logger.info(
            "Tra kho RAG: %d request, %d truy vấn, %d hit",
            len(ids),
            num_queries,
            total_hits,
            extra={"latency_ms": int((time.perf_counter() - started) * 1000)},
        )
        return results

    # ----------------------------------------------------------------------------------
    # Nội bộ
    # ----------------------------------------------------------------------------------

    def _embed_queries(self, texts: list[str]) -> NDArray[np.float32]:
        """Embed theo lô và kiểm shape, dtype, giá trị hữu hạn."""
        parts: list[NDArray[np.float32]] = []
        for start in range(0, len(texts), self._embed_batch_size):
            batch = texts[start : start + self._embed_batch_size]
            part = self._embedder.embed_queries(batch)
            if (
                not isinstance(part, np.ndarray)
                or part.dtype != np.float32
                or part.shape != (len(batch), self._embedder.dimension)
                or not np.isfinite(part).all()
            ):
                raise ExternalProviderError(
                    "Embedding truy vấn trả về sai shape, dtype hoặc giá trị."
                )
            parts.append(part)
        return np.concatenate(parts, axis=0)

    def _boosted_positions(self, topic: PlanTopic | None) -> frozenset[int]:
        """Vị trí các mẩu đúng topic được cộng điểm (rỗng khi không có topic hoặc không boost)."""
        if topic is None or topic == "Other" or self._topic_boost == 0:
            return frozenset()
        return frozenset(
            pos for pos, chunk_topic in enumerate(self._topics) if chunk_topic == topic
        )

    def _search_request(
        self,
        request: RetrievalRequest,
        items: list[tuple[int, str]],
        vectors: NDArray[np.float32],
        limit: int,
    ) -> list[RetrievalHit]:
        positions = np.arange(self.num_chunks, dtype=np.intp)
        boosted = self._boosted_positions(request.topic)
        merged: dict[int, _Candidate] = {}
        for (query_index, text), vector in zip(items, vectors, strict=True):
            for candidate in self._search_one(text, vector, positions, query_index, boosted):
                self._merge(merged, candidate)
        ordered = sorted(merged.values(), key=_sort_key)[:limit]
        assert self._index is not None  # kho rỗng đã được loại ở search_many
        return [
            RetrievalHit(
                # bản sao sâu: sửa kết quả không làm hỏng kho dùng chung
                chunk=self._index.chunks[c.position].model_copy(deep=True),
                rrf_score=c.rrf,
                cosine=c.cosine,
                dense_rank=c.dense_rank,
                bm25_rank=c.bm25_rank,
                bm25_score=c.bm25_score,
                query_indices=tuple(c.query_indices),
            )
            for c in ordered
        ]

    @staticmethod
    def _merge(merged: dict[int, _Candidate], candidate: _Candidate) -> None:
        """Gộp theo mẩu: giữ bản RRF lớn nhất, cosine lấy max, cộng dồn chỉ số truy vấn."""
        current = merged.get(candidate.position)
        if current is None:
            merged[candidate.position] = candidate
            return
        indices = current.query_indices + candidate.query_indices
        cosine = max(current.cosine, candidate.cosine)
        best = candidate if candidate.rrf > current.rrf else current
        best.query_indices = indices
        best.cosine = cosine
        merged[candidate.position] = best

    def _search_one(
        self,
        text: str,
        vector: NDArray[np.float32],
        positions: NDArray[np.intp],
        query_index: int,
        boosted: frozenset[int],
    ) -> list[_Candidate]:
        """Chạy hai nhánh cho một truy vấn và trả ứng viên có RRF (chưa cắt top_k).

        Mẩu thuộc `boosted` được cộng `self._topic_boost` vào RRF đúng một lần.
        """
        assert self._index is not None
        zero_vector = not bool(np.linalg.norm(vector) > 0)
        if zero_vector:
            cosines = np.zeros(self.num_chunks, dtype=np.float32)
        else:
            cosines = np.clip(self._index.embeddings @ vector, -1.0, 1.0)

        dense_ranks: dict[int, int] = {}
        if not zero_vector:
            top = _rank_desc(cosines, positions)[: self._candidate_pool]
            dense_ranks = {int(pos): rank for rank, pos in enumerate(top, start=1)}

        bm25_scores = np.zeros(self.num_chunks, dtype=np.float64)
        bm25_ranks: dict[int, int] = {}
        query_tokens = tokenize(text)
        if self._bm25 is not None and query_tokens:
            bm25_scores = np.asarray(self._bm25.get_scores(query_tokens), dtype=np.float64)
            positive = positions[bm25_scores[positions] > 0]
            top = _rank_desc(bm25_scores, positive)[: self._candidate_pool]
            bm25_ranks = {int(pos): rank for rank, pos in enumerate(top, start=1)}

        candidates: list[_Candidate] = []
        for pos in sorted(set(dense_ranks) | set(bm25_ranks)):
            dense_rank = dense_ranks.get(pos)
            bm25_rank = bm25_ranks.get(pos)
            rrf = sum(
                1.0 / (self._rrf_k + rank) for rank in (dense_rank, bm25_rank) if rank is not None
            )
            if pos in boosted:
                rrf += self._topic_boost
            candidates.append(
                _Candidate(
                    position=pos,
                    rrf=rrf,
                    cosine=float(cosines[pos]),
                    dense_rank=dense_rank,
                    bm25_rank=bm25_rank,
                    bm25_score=float(bm25_scores[pos]),
                    query_index=query_index,
                )
            )
        return candidates


def _has_index(settings: Settings) -> bool:
    return settings.vector_db_dir.is_dir() and (settings.vector_db_dir / _MANIFEST_FILE).is_file()


def _warn_if_stale(index: LoadedIndex, settings: Settings) -> None:
    """Chỉ cảnh báo khi index cũ; lỗi đọc nguồn thì bỏ qua."""
    manifest = index.manifest
    if not settings.concept_questions_path.is_file():
        # Container chỉ mount index, không có file nguồn: không so được nội dung, chỉ so phiên
        # bản schema/tokenizer. Trước đây nhánh này luôn báo "cũ" nhầm vì hash nguồn rỗng.
        if manifest.schema_version != INDEX_SCHEMA_VERSION or manifest.tokenizer_id != TOKENIZER_ID:
            logger.warning("Index RAG khác phiên bản schema/tokenizer, nên dựng lại.")
        else:
            logger.info("Không có file nguồn kho câu hỏi, bỏ qua so nội dung index RAG.")
        return
    include_notes = any(key.startswith(_OCR_HASH_PREFIX) for key in index.manifest.source_hashes)
    try:
        stale = is_index_stale(index.manifest, settings, include_notes=include_notes)
    except (
        OSError,
        ValueError,
    ) as exc:  # ValueError gồm UnicodeDecodeError (nguồn không phải UTF-8)
        logger.warning("Không kiểm được index RAG có cũ không (%s).", type(exc).__name__)
        return
    if stale:
        logger.warning("Index RAG đã cũ so với nguồn, nên dựng lại.")


def load_retriever(
    settings: Settings, embedder: EmbeddingClient, *, check_stale: bool = False
) -> BankRetriever:
    """Nạp index từ `settings.vector_db_dir` và dựng `BankRetriever`.

    Chưa có index thì trả retriever rỗng. Index hỏng hoặc không tương thích: báo lỗi khi
    `rag_index_strict`, ngược lại log ERROR và trả retriever rỗng. Không có cache toàn cục;
    nơi gọi (worker) giữ instance.
    """
    options = {
        "top_k": settings.rag_top_k,
        "rrf_k": settings.rag_rrf_k,
        "candidate_pool": settings.rag_candidate_pool,
        "embed_batch_size": settings.embedding_batch_size,
        "topic_boost_weight": settings.rag_topic_boost_weight,
    }
    if not _has_index(settings):
        logger.info("Chưa có index RAG, tra kho trả rỗng.")
        return BankRetriever(None, embedder, **options)
    try:
        index = load_index(settings.vector_db_dir)
        retriever = BankRetriever(index, embedder, **options)
    except (IndexIntegrityError, IndexMismatchError) as exc:
        if settings.rag_index_strict:
            raise
        logger.error("Index RAG không dùng được (%s), coi như kho rỗng.", type(exc).__name__)
        return BankRetriever(None, embedder, **options)
    if check_stale:
        _warn_if_stale(index, settings)
    return retriever
