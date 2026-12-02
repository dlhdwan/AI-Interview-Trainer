"""Unit tests cho tra kho hybrid RAG trong `src.agent1_evaluator.retriever`."""

import json
import logging
import subprocess
import sys
from collections import Counter
from collections.abc import Sequence
from datetime import UTC, datetime
from pathlib import Path

import numpy as np
import pytest
from numpy.typing import NDArray
from pydantic import ValidationError

from src.adapters.fake_embedding import FakeEmbeddingClient
from src.agent1_evaluator.bank_index import (
    INDEX_SCHEMA_VERSION,
    BankChunk,
    ChunkSource,
    IndexManifest,
    LoadedIndex,
    build_index,
    load_index,
)
from src.agent1_evaluator.retriever import (
    BankRetriever,
    RetrievalHit,
    RetrievalRequest,
    load_retriever,
)
from src.core.config import PROJECT_ROOT, Settings
from src.core.errors import ExternalProviderError, IndexIntegrityError, IndexMismatchError
from src.knowledge.tokenizer import TOKENIZER_ID, tokenize
from src.schemas.public import Topic


class _CountingEmbeddingClient:
    """Bọc FakeEmbeddingClient để đếm số lần và kích thước từng lô gọi embed_queries."""

    def __init__(self, dimension: int = 64) -> None:
        self._inner = FakeEmbeddingClient(dimension=dimension)
        self.query_batches: list[list[str]] = []

    @property
    def provider(self) -> str:
        return self._inner.provider

    @property
    def model_id(self) -> str:
        return self._inner.model_id

    @property
    def dimension(self) -> int:
        return self._inner.dimension

    def embed_documents(self, texts: Sequence[str]) -> NDArray[np.float32]:
        return self._inner.embed_documents(texts)

    def embed_queries(self, texts: Sequence[str]) -> NDArray[np.float32]:
        self.query_batches.append(list(texts))
        return self._inner.embed_queries(texts)


class _BadEmbeddingClient:
    """Embedder giả trả về ma trận sai shape, dtype hoặc chứa giá trị không hữu hạn."""

    def __init__(
        self,
        *,
        dimension: int = 64,
        bad_mode: str,
    ) -> None:
        self._dimension = dimension
        self._bad_mode = bad_mode

    @property
    def provider(self) -> str:
        return "fake"

    @property
    def model_id(self) -> str:
        return "fake-hashing-v1"

    @property
    def dimension(self) -> int:
        return self._dimension

    def embed_documents(self, texts: Sequence[str]) -> NDArray[np.float32]:
        return np.zeros((len(texts), self._dimension), dtype=np.float32)

    def embed_queries(self, texts: Sequence[str]) -> NDArray[np.float32]:
        n = len(texts)
        if self._bad_mode == "wrong_dim":
            return np.zeros((n, 32), dtype=np.float32)
        if self._bad_mode == "wrong_rows":
            return np.zeros((n + 1, self._dimension), dtype=np.float32)
        if self._bad_mode == "wrong_dtype":
            return np.zeros((n, self._dimension), dtype=np.float64)  # type: ignore[return-value]
        if self._bad_mode == "nan":
            arr = np.ones((n, self._dimension), dtype=np.float32)
            arr[0, 0] = np.nan
            return arr
        arr = np.ones((n, self._dimension), dtype=np.float32)
        arr[0, 0] = np.inf
        return arr


def _make_chunk(
    chunk_id: str,
    *,
    topic: Topic | None,
    embed_text: str,
    bm25_text: str | None = None,
    kind: str = "note_qa",
) -> BankChunk:
    """Tạo một BankChunk giả hợp lệ phục vụ test tra kho."""
    return BankChunk(
        chunk_id=chunk_id,
        kind=kind,  # type: ignore[arg-type]
        embed_text=embed_text,
        bm25_text=embed_text if bm25_text is None else bm25_text,
        topic=topic,
        difficulty_tier=None,
        review_status=None,
        source=ChunkSource(file="fake.pdf", source_slug="fake", pages=[1]),
        chapter_title=None,
        section_title=None,
        question=embed_text if kind == "note_qa" else None,
        body=embed_text,
        concept=None,
    )


def _make_loaded_index(
    chunks: list[BankChunk],
    embedder: FakeEmbeddingClient | _CountingEmbeddingClient,
    *,
    bm25_tokens: list[list[str]] | None = None,
) -> LoadedIndex:
    """Dựng LoadedIndex trong bộ nhớ từ danh sách BankChunk giả."""
    if chunks:
        embeddings = embedder.embed_documents([c.embed_text for c in chunks])
    else:
        embeddings = np.zeros((0, embedder.dimension), dtype=np.float32)
    tokens = [tokenize(c.bm25_text) for c in chunks] if bm25_tokens is None else bm25_tokens
    manifest = IndexManifest(
        schema_version=INDEX_SCHEMA_VERSION,
        created_at=datetime(2026, 11, 27, tzinfo=UTC),
        embedding_provider=embedder.provider,
        embedding_model=embedder.model_id,
        embedding_dim=embedder.dimension,
        normalized=True,
        tokenizer_id=TOKENIZER_ID,
        num_chunks=len(chunks),
        counts_by_kind=dict(Counter(c.kind for c in chunks)),
        dropped_duplicates=0,
        source_hashes={},
        file_hashes={},
    )
    return LoadedIndex(
        manifest=manifest,
        chunks=chunks,
        embeddings=embeddings,
        bm25_tokens=tokens,
    )


def _sample_chunks() -> list[BankChunk]:
    """Tạo kho mẫu gồm 6 mẩu phủ nhiều topic và một mẩu không có topic."""
    return [
        _make_chunk(
            "chunk_a",
            topic="NLP_LLM",
            embed_text=(
                "LoRA fine-tuning (low-rank adaptation): vì sao chỉ cập nhật ma trận hạng thấp?"
            ),
            bm25_text=(
                "LoRA fine-tuning low-rank adaptation: vì sao chỉ cập nhật ma trận hạng thấp?"
            ),
        ),
        _make_chunk(
            "chunk_b",
            topic="NLP_LLM",
            embed_text="Fine-tuning toàn bộ mô hình ngôn ngữ lớn tốn gì?",
        ),
        _make_chunk(
            "chunk_c",
            topic="GenAI_RAG_Agents",
            embed_text="RAG: hybrid search gộp BM25 và dense như thế nào?",
        ),
        _make_chunk(
            "chunk_d",
            topic="ML_Fundamentals",
            embed_text="Data leakage là gì, rò rỉ dữ liệu khi chia train/test?",
        ),
        _make_chunk(
            "chunk_e",
            topic="DL_PyTorch",
            embed_text="PyTorch autograd tính gradient ra sao?",
        ),
        _make_chunk(
            "chunk_f",
            topic=None,
            embed_text="Glossary: token, embedding và vector index.",
            kind="note_section",
        ),
    ]


def _make_settings(tmp_path: Path, **overrides: object) -> Settings:
    """Tạo Settings trỏ toàn bộ dữ liệu và vector_db vào tmp_path."""
    return Settings(
        _env_file=None,
        data_dir=tmp_path,
        interview_bank_dir=tmp_path / "interview_bank",
        vector_db_dir=tmp_path / "vector_db",
        embedding_provider="fake",
        **overrides,  # type: ignore[arg-type]
    )


def _write_sample_concepts(
    path: Path,
    *,
    question_text: str = "Data leakage xảy ra khi nào?",
) -> None:
    """Ghi 2 câu hỏi concept giả hợp lệ vào file JSON (không import sealed.py)."""
    payload = {
        "schema_version": 1,
        "questions": [
            {
                "id": "ml_leak_01",
                "topic": "ML_Fundamentals",
                "difficulty_tier": "fundamental",
                "question": question_text,
                "core_technical_truth": "TRUTH_SECRET_ALPHA dùng cho chấm điểm nội bộ.",
                "must_have_keys": [
                    {"key": "Fit scaler chỉ trên tập train.", "points": 5.0},
                    {"key": "Rò rỉ làm sai lệch điểm đánh giá.", "points": 5.0},
                ],
                "red_flags": [],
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
                    {"key": "LayerNorm chuẩn hóa theo đặc trưng từng mẫu.", "points": 5.0},
                ],
                "red_flags": [],
                "review_status": "draft",
                "reviewed_by": None,
                "reviewed_at": None,
                "source": None,
            },
        ],
    }
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")


def test_search_keyword_match_ranks_target_first() -> None:
    """Ca 1: truy vấn khớp từ khóa đưa mẩu tương ứng lên đầu với bm25_rank == 1."""
    embedder = FakeEmbeddingClient(dimension=64)
    index = _make_loaded_index(_sample_chunks(), embedder)
    retriever = BankRetriever(index, embedder)

    hits = retriever.search("LoRA")

    assert len(hits) > 0
    assert hits[0].chunk.chunk_id == "chunk_a"
    assert hits[0].bm25_rank == 1
    assert hits[0].rrf_score > 0
    assert hits[0].query_indices == (0,)


def test_search_branch_scores_and_rrf_formula() -> None:
    """Ca 2: rank từng nhánh hợp lệ, RRF đúng công thức và candidate_pool giới hạn pool."""
    embedder = FakeEmbeddingClient(dimension=64)
    index = _make_loaded_index(_sample_chunks(), embedder)
    rrf_k = 60
    retriever = BankRetriever(index, embedder, top_k=6, rrf_k=rrf_k)

    hits = retriever.search("LoRA fine-tuning")
    assert len(hits) > 0
    for hit in hits:
        assert hit.dense_rank is None or hit.dense_rank >= 1
        assert hit.bm25_rank is None or hit.bm25_rank >= 1
        assert hit.dense_rank is not None or hit.bm25_rank is not None
        assert -1.0 - 1e-5 <= hit.cosine <= 1.0 + 1e-5
        expected_rrf = (1.0 / (rrf_k + hit.dense_rank) if hit.dense_rank is not None else 0.0) + (
            1.0 / (rrf_k + hit.bm25_rank) if hit.bm25_rank is not None else 0.0
        )
        assert hit.rrf_score == pytest.approx(expected_rrf)

    # Kiểm candidate_pool=2 giới hạn số hạng tối đa trong mỗi nhánh và loại mẩu ngoài pool
    pooled_retriever = BankRetriever(index, embedder, top_k=6, rrf_k=rrf_k, candidate_pool=2)
    pooled_hits = pooled_retriever.search("LoRA")
    assert 2 <= len(pooled_hits) <= 4
    for hit in pooled_hits:
        assert hit.dense_rank is None or hit.dense_rank <= 2
        assert hit.bm25_rank is None or hit.bm25_rank <= 2


def test_search_ordering_and_top_k_override() -> None:
    """Ca 3: kết quả giảm dần theo rrf_score, cắt đúng top_k và cho phép ghi đè ở lời gọi."""
    embedder = FakeEmbeddingClient(dimension=64)
    index = _make_loaded_index(_sample_chunks(), embedder)
    retriever = BankRetriever(index, embedder, top_k=2)

    default_hits = retriever.search("LoRA")
    assert len(default_hits) <= 2
    assert [h.rrf_score for h in default_hits] == sorted(
        (h.rrf_score for h in default_hits), reverse=True
    )

    expanded_hits = retriever.search("LoRA", top_k=4)
    assert len(expanded_hits) == 4
    assert [h.rrf_score for h in expanded_hits] == sorted(
        (h.rrf_score for h in expanded_hits), reverse=True
    )

    single_hits = retriever.search("LoRA", top_k=1)
    assert len(single_hits) == 1
    assert single_hits[0].chunk.chunk_id == expanded_hits[0].chunk.chunk_id


def test_search_deterministic_and_breaks_ties_by_index_order() -> None:
    """Ca 4: gọi lặp lại cho kết quả giống nhau; hòa điểm giữ mẩu đứng trước trong index."""
    embedder = FakeEmbeddingClient(dimension=64)
    index = _make_loaded_index(_sample_chunks(), embedder)
    retriever = BankRetriever(index, embedder, top_k=5)

    first_run = retriever.search("RAG hybrid BM25")
    second_run = retriever.search("RAG hybrid BM25")
    assert first_run == second_run

    dup_chunks = [
        _make_chunk("dup_first", topic="NLP_LLM", embed_text="Tokenization trong LLM"),
        _make_chunk("dup_second", topic="NLP_LLM", embed_text="Tokenization trong LLM"),
    ]
    dup_retriever = BankRetriever(_make_loaded_index(dup_chunks, embedder), embedder, top_k=2)
    dup_hits = dup_retriever.search("Tokenization")
    assert [h.chunk.chunk_id for h in dup_hits] == ["dup_first", "dup_second"]


def test_search_topic_filtering_other_and_empty_topic() -> None:
    """Ca 5: boost mềm ưu tiên mẩu đúng topic lên đầu; Other == None; topic vắng fallback."""
    embedder = FakeEmbeddingClient(dimension=64)
    index = _make_loaded_index(_sample_chunks(), embedder)
    retriever = BankRetriever(index, embedder, top_k=10)

    pytorch_hits = retriever.search("PyTorch", topic="DL_PyTorch")
    assert len(pytorch_hits) > 0
    assert pytorch_hits[0].chunk.chunk_id == "chunk_e"

    hits_none = retriever.search("token embedding", topic=None)
    hits_other = retriever.search("token embedding", topic="Other")
    assert hits_other == hits_none
    assert any(h.chunk.topic is None for h in hits_none)

    assert retriever.search("PyTorch", topic="Data_Pipeline") == retriever.search(
        "PyTorch", topic=None
    )


def test_bm25_idf_computed_on_full_corpus_across_topic_filter() -> None:
    """Ca 6: IDF của BM25 tính trên toàn kho nên bm25_score của mẩu không đổi khi lọc topic."""
    embedder = FakeEmbeddingClient(dimension=64)
    index = _make_loaded_index(_sample_chunks(), embedder)
    retriever = BankRetriever(index, embedder, top_k=10)

    unfiltered = {h.chunk.chunk_id: h for h in retriever.search("LoRA", topic=None)}
    filtered = {h.chunk.chunk_id: h for h in retriever.search("LoRA", topic="NLP_LLM")}

    assert "chunk_a" in unfiltered
    assert "chunk_a" in filtered
    assert filtered["chunk_a"].bm25_score == pytest.approx(unfiltered["chunk_a"].bm25_score)


def test_bm25_only_ranks_positive_scores() -> None:
    """Ca 7: truy vấn chỉ gồm từ lạ không có trong kho khiến mọi hit có bm25_rank is None."""
    embedder = FakeEmbeddingClient(dimension=64)
    index = _make_loaded_index(_sample_chunks(), embedder)
    retriever = BankRetriever(index, embedder, top_k=5)

    hits = retriever.search("xyzabc qwerty")

    assert len(hits) > 0
    assert all(h.bm25_rank is None for h in hits)
    assert all(h.bm25_score == 0.0 for h in hits)
    assert all(h.dense_rank is not None for h in hits)


def test_search_degenerate_and_blank_queries() -> None:
    """Ca 8: truy vấn chỉ có dấu câu trả rỗng không lỗi; khoảng trắng không gọi embed_queries."""
    counting_embedder = _CountingEmbeddingClient(dimension=64)
    index = _make_loaded_index(_sample_chunks(), counting_embedder)
    retriever = BankRetriever(index, counting_embedder)

    assert retriever.search("?!") == []
    counting_embedder.query_batches.clear()

    assert retriever.search("   ") == []
    assert retriever.search("") == []
    assert counting_embedder.query_batches == []


def test_search_many_deduplicates_and_merges_scores_and_query_indices() -> None:
    """Ca 9: gom nhiều truy vấn cùng nhu cầu bỏ trùng chunk_id, lấy max cosine và max RRF."""
    embedder = FakeEmbeddingClient(dimension=64)
    index = _make_loaded_index(_sample_chunks(), embedder)
    retriever = BankRetriever(index, embedder, top_k=6)

    q0 = "LoRA là gì"
    q1 = "low-rank adaptation LoRA"
    single0 = {h.chunk.chunk_id: h for h in retriever.search(q0, top_k=6)}
    single1 = {h.chunk.chunk_id: h for h in retriever.search(q1, top_k=6)}

    results = retriever.search_many([RetrievalRequest(request_id="R1", queries=[q0, q1])])
    hits = results["R1"]
    chunk_ids = [h.chunk.chunk_id for h in hits]
    assert len(chunk_ids) == len(set(chunk_ids))

    hit_a = next(h for h in hits if h.chunk.chunk_id == "chunk_a")
    assert hit_a.query_indices == (0, 1)
    assert hit_a.cosine == pytest.approx(max(single0["chunk_a"].cosine, single1["chunk_a"].cosine))
    assert hit_a.rrf_score == pytest.approx(
        max(single0["chunk_a"].rrf_score, single1["chunk_a"].rrf_score)
    )

    # Truy vấn rỗng đứng trước vẫn giữ nguyên chỉ số gốc cho truy vấn hợp lệ đứng sau
    sparse_res = retriever.search_many(
        [RetrievalRequest(request_id="R_sparse", queries=["   ", "LoRA"])]
    )["R_sparse"]
    sparse_a = next(h for h in sparse_res if h.chunk.chunk_id == "chunk_a")
    assert sparse_a.query_indices == (1,)


def test_search_many_batches_multiple_requests_and_preserves_order() -> None:
    """Ca 10: nhiều request trả đủ key theo thứ tự; embed_queries gọi theo đúng batch size."""
    counting_embedder = _CountingEmbeddingClient(dimension=64)
    index = _make_loaded_index(_sample_chunks(), counting_embedder)
    retriever = BankRetriever(index, counting_embedder, embed_batch_size=32)

    requests = [
        RetrievalRequest(request_id="R1", queries=["LoRA"], topic="NLP_LLM"),
        RetrievalRequest(
            request_id="R2",
            queries=["RAG hybrid", "PyTorch autograd"],
            topic="Other",
        ),
        RetrievalRequest(request_id="R3", queries=[""]),
    ]
    results = retriever.search_many(requests)

    assert list(results.keys()) == ["R1", "R2", "R3"]
    assert results["R3"] == []
    assert len(results["R1"]) > 0
    assert results["R1"][0].chunk.topic == "NLP_LLM"
    assert len(counting_embedder.query_batches) == 1
    assert counting_embedder.query_batches[0] == ["LoRA", "RAG hybrid", "PyTorch autograd"]

    # Kiểm chia lô với embed_batch_size=2 cho 5 truy vấn hợp lệ -> gọi 3 lần (2, 2, 1)
    counting_embedder.query_batches.clear()
    batched_retriever = BankRetriever(index, counting_embedder, embed_batch_size=2)
    batched_requests = [
        RetrievalRequest(request_id="B1", queries=["LoRA", "RAG", "   "]),
        RetrievalRequest(request_id="B2", queries=["Data leakage", "PyTorch", "BM25"]),
    ]
    batched_retriever.search_many(batched_requests)
    assert [len(batch) for batch in counting_embedder.query_batches] == [2, 2, 1]


def test_validation_errors_on_duplicate_request_id_and_invalid_inputs() -> None:
    """Ca 11: bắt request_id trùng, schema RetrievalRequest sai và tham số khởi tạo < 1."""
    embedder = FakeEmbeddingClient(dimension=64)
    index = _make_loaded_index(_sample_chunks(), embedder)
    retriever = BankRetriever(index, embedder)

    with pytest.raises(ValueError):
        retriever.search_many(
            [
                RetrievalRequest(request_id="DUP", queries=["LoRA"]),
                RetrievalRequest(request_id="DUP", queries=["RAG"]),
            ]
        )

    with pytest.raises(ValidationError):
        RetrievalRequest(request_id="R1", queries=[])

    with pytest.raises(ValidationError):
        RetrievalRequest(request_id="", queries=["LoRA"])

    with pytest.raises(ValidationError):
        RetrievalRequest(
            request_id="R1",
            queries=["LoRA"],
            topic="MLOps_Deployment",  # type: ignore[arg-type]
        )

    with pytest.raises(ValidationError):
        RetrievalRequest(
            request_id="R1",
            queries=["LoRA"],
            extra_field="invalid",  # type: ignore[call-arg]
        )

    for bad_kwargs in (
        {"top_k": 0},
        {"rrf_k": 0},
        {"candidate_pool": 0},
        {"embed_batch_size": 0},
    ):
        with pytest.raises(ValueError):
            BankRetriever(index, embedder, **bad_kwargs)  # type: ignore[arg-type]

    hits = retriever.search("LoRA")
    assert hits and isinstance(hits[0], RetrievalHit)
    with pytest.raises(ValidationError):
        hits[0].rrf_score = 999.0  # type: ignore[misc]


def test_empty_retriever_none_and_zero_chunk_index(tmp_path: Path) -> None:
    """Ca 12: kho None hoặc index 0 mẩu trả rỗng, không lỗi BM25 và không gọi embed_queries."""
    counting_embedder = _CountingEmbeddingClient(dimension=64)

    none_retriever = BankRetriever(None, counting_embedder)
    assert none_retriever.is_empty is True
    assert none_retriever.num_chunks == 0
    assert none_retriever.search("LoRA") == []
    assert none_retriever.search_many([RetrievalRequest(request_id="R1", queries=["LoRA"])]) == {
        "R1": []
    }
    assert counting_embedder.query_batches == []

    # Dựng index 0 mẩu từ thư mục trống rồi nạp lại
    empty_settings = _make_settings(tmp_path / "empty_bank")
    manifest = build_index(empty_settings, counting_embedder, include_notes=True)
    assert manifest.num_chunks == 0

    loaded_empty = load_index(empty_settings.vector_db_dir)
    zero_retriever = BankRetriever(loaded_empty, counting_embedder)
    assert zero_retriever.is_empty is True
    assert zero_retriever.num_chunks == 0
    assert zero_retriever.search("LoRA") == []
    assert zero_retriever.search_many([RetrievalRequest(request_id="R1", queries=["LoRA"])]) == {
        "R1": []
    }
    assert counting_embedder.query_batches == []


def test_all_empty_bm25_tokens_disables_bm25_without_error() -> None:
    """Ca 13: mọi mẩu có bm25_tokens rỗng thì tắt BM25 không lỗi, nhánh dense vẫn chạy."""
    embedder = FakeEmbeddingClient(dimension=64)
    chunks = _sample_chunks()[:2]
    index = _make_loaded_index(chunks, embedder, bm25_tokens=[[], []])

    retriever = BankRetriever(index, embedder, top_k=2)
    assert retriever.is_empty is False
    assert retriever.num_chunks == 2

    hits = retriever.search("LoRA")
    assert len(hits) > 0
    assert all(h.bm25_rank is None for h in hits)
    assert all(h.bm25_score == 0.0 for h in hits)
    assert all(h.dense_rank is not None for h in hits)


@pytest.mark.parametrize("bad_mode", ["wrong_dim", "wrong_rows", "wrong_dtype", "nan", "inf"])
def test_embedder_bad_output_raises_external_provider_error(bad_mode: str) -> None:
    """Ca 14: embed_queries trả sai shape, dtype hoặc NaN/Inf báo ExternalProviderError."""
    base_embedder = FakeEmbeddingClient(dimension=64)
    index = _make_loaded_index(_sample_chunks(), base_embedder)
    bad_embedder = _BadEmbeddingClient(dimension=64, bad_mode=bad_mode)
    retriever = BankRetriever(index, bad_embedder)

    with pytest.raises(ExternalProviderError):
        retriever.search("LoRA")


def test_incompatible_embedder_raises_index_mismatch_error() -> None:
    """Ca 15: index dựng ở 64 chiều nạp với embedder 32 chiều báo IndexMismatchError."""
    index = _make_loaded_index(_sample_chunks(), FakeEmbeddingClient(dimension=64))

    with pytest.raises(IndexMismatchError):
        BankRetriever(index, FakeEmbeddingClient(dimension=32))


def test_load_retriever_missing_dir_and_missing_manifest(
    tmp_path: Path,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Ca 16a-b: thiếu vector_db_dir hoặc thiếu manifest.json trả retriever rỗng không lỗi."""
    embedder = FakeEmbeddingClient(dimension=64)

    missing_dir_settings = _make_settings(tmp_path / "missing_dir")
    with caplog.at_level(logging.INFO):
        retriever_no_dir = load_retriever(missing_dir_settings, embedder)
    assert retriever_no_dir.is_empty is True
    assert retriever_no_dir.search("LoRA") == []

    missing_manifest_settings = _make_settings(tmp_path / "empty_dir")
    missing_manifest_settings.vector_db_dir.mkdir(parents=True, exist_ok=True)
    retriever_no_manifest = load_retriever(missing_manifest_settings, embedder)
    assert retriever_no_manifest.is_empty is True


def test_load_retriever_corrupt_manifest_strict_and_non_strict(
    tmp_path: Path,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Ca 16c: manifest rác raise IndexIntegrityError khi strict; non-strict trả rỗng và log."""
    embedder = FakeEmbeddingClient(dimension=64)
    settings = _make_settings(tmp_path, rag_index_strict=True)
    _write_sample_concepts(settings.concept_questions_path)
    build_index(settings, embedder, include_notes=False)

    (settings.vector_db_dir / "manifest.json").write_text("{corrupt", encoding="utf-8")

    with pytest.raises(IndexIntegrityError):
        load_retriever(settings, embedder)

    non_strict_settings = _make_settings(tmp_path, rag_index_strict=False)
    with caplog.at_level(logging.ERROR):
        fallback = load_retriever(non_strict_settings, embedder)
    assert fallback.is_empty is True
    assert any(record.levelno == logging.ERROR for record in caplog.records)


def test_load_retriever_mismatch_strict_and_non_strict(
    tmp_path: Path,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Ca 16d: lệch embedding raise IndexMismatchError khi strict; non-strict trả rỗng."""
    settings_64 = _make_settings(tmp_path, rag_index_strict=True)
    _write_sample_concepts(settings_64.concept_questions_path)
    build_index(settings_64, FakeEmbeddingClient(dimension=64), include_notes=False)

    embedder_32 = FakeEmbeddingClient(dimension=32)
    with pytest.raises(IndexMismatchError):
        load_retriever(settings_64, embedder_32)

    non_strict_settings = _make_settings(tmp_path, rag_index_strict=False)
    with caplog.at_level(logging.ERROR):
        fallback = load_retriever(non_strict_settings, embedder_32)
    assert fallback.is_empty is True
    assert any(record.levelno == logging.ERROR for record in caplog.records)


def test_load_retriever_valid_index_and_respects_settings(tmp_path: Path) -> None:
    """Ca 16e: nạp index hợp lệ khớp num_chunks, trả hit và tôn trọng rag_top_k."""
    embedder = FakeEmbeddingClient(dimension=64)
    settings = _make_settings(tmp_path, rag_top_k=1)
    _write_sample_concepts(settings.concept_questions_path)
    manifest = build_index(settings, embedder, include_notes=False)

    retriever = load_retriever(settings, embedder)
    assert retriever.is_empty is False
    assert retriever.num_chunks == manifest.num_chunks

    hits = retriever.search("Data leakage")
    assert len(hits) == 1
    assert hits[0].chunk.chunk_id == "cq:ml_leak_01"


def test_load_retriever_check_stale_logs_warning_and_returns_usable_retriever(
    tmp_path: Path,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Ca 16f: check_stale=True ghi WARNING khi nguồn đổi nhưng vẫn trả retriever dùng được."""
    embedder = FakeEmbeddingClient(dimension=64)
    settings = _make_settings(tmp_path)
    _write_sample_concepts(settings.concept_questions_path)
    build_index(settings, embedder, include_notes=False)

    # Sửa file nguồn để index trở thành cũ
    _write_sample_concepts(
        settings.concept_questions_path,
        question_text="Data leakage xảy ra khi chia dữ liệu thế nào?",
    )

    caplog.clear()
    with caplog.at_level(logging.WARNING):
        retriever_no_check = load_retriever(settings, embedder, check_stale=False)
    assert not any(record.levelno == logging.WARNING for record in caplog.records)
    assert retriever_no_check.is_empty is False

    caplog.clear()
    with caplog.at_level(logging.WARNING):
        retriever_checked = load_retriever(settings, embedder, check_stale=True)
    assert any(record.levelno == logging.WARNING for record in caplog.records)
    assert retriever_checked.is_empty is False
    assert len(retriever_checked.search("Data leakage")) > 0


def test_search_many_logs_only_metrics_and_never_leaks_content(
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Ca 17: log ở mức DEBUG/INFO không chứa text truy vấn, chunk_id hay nội dung mẩu."""
    embedder = FakeEmbeddingClient(dimension=64)
    chunks = [
        _make_chunk(
            "note:SECRET_ID_789",
            topic="NLP_LLM",
            embed_text="SECRET_CHUNK_456 nội dung bí mật",
            bm25_text="SECRET_CHUNK_456 nội dung bí mật",
        ),
        _make_chunk(
            "note:decoy_1",
            topic="DL_PyTorch",
            embed_text="PyTorch autograd tính đạo hàm ngược",
        ),
        _make_chunk(
            "note:decoy_2",
            topic="ML_Fundamentals",
            embed_text="Data leakage khi chia tập huấn luyện",
        ),
    ]
    retriever = BankRetriever(_make_loaded_index(chunks, embedder), embedder)

    with caplog.at_level(logging.DEBUG):
        hits = retriever.search_many(
            [RetrievalRequest(request_id="R1", queries=["SECRET_QUERY_123 bí mật"])]
        )["R1"]

    assert len(hits) >= 1
    # Đảm bảo nhánh BM25 đã thực sự chạy trên kho >= 3 mẩu
    assert any(
        h.chunk.chunk_id == "note:SECRET_ID_789" and h.bm25_rank is not None and h.bm25_score > 0
        for h in hits
    )
    info_records = [r for r in caplog.records if r.levelno == logging.INFO]
    assert len(info_records) >= 1
    assert any("latency_ms" in r.__dict__ for r in info_records)

    forbidden_markers = ("SECRET_QUERY_123", "SECRET_CHUNK_456", "SECRET_ID_789")
    for record in caplog.records:
        message = record.getMessage()
        for marker in forbidden_markers:
            assert marker not in message
            for value in record.__dict__.values():
                assert marker not in str(value)


def test_importing_retriever_does_not_pull_agent2_or_api_modules() -> None:
    """Import src.agent1_evaluator.retriever không kéo Agent 2, API hay interview_flow."""
    script = (
        "import sys, src.agent1_evaluator.retriever; "
        "forbidden = ('src.agent2_interviewer', 'src.api', 'src.interview_flow'); "
        "leaked = [m for m in sys.modules if m == forbidden[2] or m.startswith(forbidden[:2])]; "
        "assert not leaked, leaked"
    )
    result = subprocess.run(
        [sys.executable, "-c", script],
        capture_output=True,
        text=True,
        cwd=PROJECT_ROOT,
        check=False,
    )
    assert result.returncode == 0, result.stdout + result.stderr


def test_bm25_small_corpus_one_and_two_chunks_rank_first() -> None:
    """Hồi quy lỗi 1: kho 1 mẩu và 2 mẩu vẫn cho điểm BM25 > 0 và xếp hạng 1 khi khớp."""
    embedder = FakeEmbeddingClient(dimension=64)

    one_chunk = [_make_chunk("only_1", topic="NLP_LLM", embed_text="LoRA fine-tuning hiệu quả")]
    one_retriever = BankRetriever(_make_loaded_index(one_chunk, embedder), embedder)
    one_hits = one_retriever.search("LoRA")
    assert len(one_hits) == 1
    assert one_hits[0].chunk.chunk_id == "only_1"
    assert one_hits[0].bm25_score > 0
    assert one_hits[0].bm25_rank == 1

    two_chunks = [
        _make_chunk("two_1", topic="NLP_LLM", embed_text="LoRA cập nhật ma trận hạng thấp"),
        _make_chunk("two_2", topic="DL_PyTorch", embed_text="PyTorch autograd tính đạo hàm"),
    ]
    two_retriever = BankRetriever(_make_loaded_index(two_chunks, embedder), embedder, top_k=2)
    two_hits = two_retriever.search("LoRA", top_k=2)
    by_id = {h.chunk.chunk_id: h for h in two_hits}
    assert "two_1" in by_id
    assert by_id["two_1"].bm25_score > 0
    assert by_id["two_1"].bm25_rank == 1
    if "two_2" in by_id:
        assert by_id["two_2"].bm25_score == 0.0
        assert by_id["two_2"].bm25_rank is None


def test_bm25_common_term_positive_and_monotonic_below_rare_term() -> None:
    """Hồi quy lỗi 1: từ ở hơn nửa kho có điểm > 0 nhưng thấp hơn từ ở nửa kho và từ hiếm."""
    embedder = FakeEmbeddingClient(dimension=64)
    # 6 mẩu cùng độ dài (4 từ tách biệt) để loại nhiễu chuẩn hóa độ dài tài liệu
    chunks = [
        _make_chunk("doc_0", topic="NLP_LLM", embed_text="commonword midword rareword alphaone"),
        _make_chunk("doc_1", topic="NLP_LLM", embed_text="commonword midword wordb alphatwo"),
        _make_chunk("doc_2", topic="NLP_LLM", embed_text="commonword midword wordc alphathree"),
        _make_chunk("doc_3", topic="NLP_LLM", embed_text="commonword wordd worde alphafour"),
        _make_chunk("doc_4", topic="NLP_LLM", embed_text="othera wordf wordg alphafive"),
        _make_chunk("doc_5", topic="NLP_LLM", embed_text="otherb wordh wordi alphasix"),
    ]
    retriever = BankRetriever(_make_loaded_index(chunks, embedder), embedder, top_k=6)

    common_by_id = {h.chunk.chunk_id: h for h in retriever.search("commonword", top_k=6)}
    for cid in ("doc_0", "doc_1", "doc_2", "doc_3"):
        assert common_by_id[cid].bm25_score > 0
        assert common_by_id[cid].bm25_rank is not None
    for cid in ("doc_4", "doc_5"):
        if cid in common_by_id:
            assert common_by_id[cid].bm25_score == 0.0
            assert common_by_id[cid].bm25_rank is None

    mid_by_id = {h.chunk.chunk_id: h for h in retriever.search("midword", top_k=6)}
    rare_by_id = {h.chunk.chunk_id: h for h in retriever.search("rareword", top_k=6)}

    score_common = common_by_id["doc_0"].bm25_score
    score_mid = mid_by_id["doc_0"].bm25_score
    score_rare = rare_by_id["doc_0"].bm25_score
    assert 0.0 < score_common < score_mid < score_rare
    assert rare_by_id["doc_0"].bm25_rank == 1


def test_mutating_hit_chunk_does_not_affect_subsequent_searches(tmp_path: Path) -> None:
    """Hồi quy lỗi 2: sửa hit.chunk kể cả trường lồng nhau không làm đổi kết quả lần sau."""
    embedder = FakeEmbeddingClient(dimension=64)
    settings = _make_settings(tmp_path)
    _write_sample_concepts(settings.concept_questions_path)
    build_index(settings, embedder, include_notes=False)
    retriever = load_retriever(settings, embedder)

    first_hits = retriever.search("Data leakage")
    assert len(first_hits) > 0
    first_chunk = first_hits[0].chunk
    original_body = first_chunk.body
    original_question = first_chunk.question
    original_pages = list(first_chunk.source.pages)
    assert first_chunk.concept is not None
    original_truth = first_chunk.concept.core_technical_truth

    # Thay đổi trực tiếp trên hit trả về để kiểm tra kho dùng chung không bị ảnh hưởng
    first_chunk.body = "MUTATED_BODY"
    first_chunk.question = "MUTATED_QUESTION"
    first_chunk.source.pages.append(999)
    first_chunk.concept.core_technical_truth = "MUTATED_TRUTH"
    first_chunk.concept = None

    second_hits = retriever.search("Data leakage")
    assert len(second_hits) > 0
    second_chunk = second_hits[0].chunk
    assert second_chunk is not first_chunk
    assert second_chunk.body == original_body
    assert second_chunk.question == original_question
    assert second_chunk.source.pages == original_pages
    assert second_chunk.concept is not None
    assert second_chunk.concept.core_technical_truth == original_truth


def test_load_retriever_check_stale_non_utf8_source_warns_without_raising(
    tmp_path: Path,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Hồi quy lỗi 3: check_stale=True với nguồn không phải UTF-8 cảnh báo, không ném lỗi."""
    embedder = FakeEmbeddingClient(dimension=64)
    settings = _make_settings(tmp_path)
    _write_sample_concepts(settings.concept_questions_path)
    build_index(settings, embedder, include_notes=False)

    # Ghi byte không phải UTF-8 vào file nguồn để tái hiện lỗi đọc nguồn khi kiểm cũ
    settings.concept_questions_path.write_bytes(b"\xff\xfe\xfa")

    with caplog.at_level(logging.WARNING):
        retriever = load_retriever(settings, embedder, check_stale=True)

    assert any(record.levelno == logging.WARNING for record in caplog.records)
    assert retriever.is_empty is False
    assert len(retriever.search("Data leakage")) > 0


def _soft_boost_chunks() -> list[BankChunk]:
    """Tạo kho nhỏ gồm mẩu khác topic khớp sát, mẩu đúng topic khớp yếu và mẩu nhiễu."""
    return [
        _make_chunk(
            "x_off",
            topic="NLP_LLM",
            embed_text="LoRA hạng thấp cập nhật ma trận",
        ),
        _make_chunk(
            "y_on",
            topic="DL_PyTorch",
            embed_text="PyTorch autograd cập nhật gradient tối ưu",
        ),
        _make_chunk(
            "noise_1",
            topic="ML_Fundamentals",
            embed_text="Đánh giá phân loại bằng đường cong ROC",
        ),
        _make_chunk(
            "noise_2",
            topic="GenAI_RAG_Agents",
            embed_text="Truy xuất tài liệu kết hợp bộ nhớ dài hạn",
        ),
        _make_chunk(
            "noise_3",
            topic="Data_Pipeline",
            embed_text="Kiểm tra chất lượng luồng dữ liệu ETL",
        ),
        _make_chunk(
            "noise_4",
            topic="Behavioral",
            embed_text="Giao tiếp kỹ thuật khi xử lý sự cố nhóm",
        ),
    ]


def test_topic_boost_applied_once_for_single_and_multi_query() -> None:
    """T5.1: boost cộng đúng 1/(k+1) cho mẩu đúng topic dù tra 1 hay nhiều truy vấn."""
    embedder = FakeEmbeddingClient(dimension=64)
    index = _make_loaded_index(_sample_chunks(), embedder)
    retriever = BankRetriever(index, embedder, rrf_k=60, topic_boost_weight=1.0, top_k=10)
    expected_boost = 1.0 / 61.0

    hits_none = {h.chunk.chunk_id: h for h in retriever.search("LoRA fine-tuning", topic=None)}
    hits_topic = {
        h.chunk.chunk_id: h for h in retriever.search("LoRA fine-tuning", topic="NLP_LLM")
    }
    common_ids = set(hits_none) & set(hits_topic)
    assert len(common_ids) > 0
    for cid in common_ids:
        diff = hits_topic[cid].rrf_score - hits_none[cid].rrf_score
        if hits_topic[cid].chunk.topic == "NLP_LLM":
            assert diff == pytest.approx(expected_boost)
        else:
            assert diff == pytest.approx(0.0)

    queries = ["LoRA fine-tuning", "cập nhật ma trận hạng thấp"]
    many_none = {
        h.chunk.chunk_id: h
        for h in retriever.search_many([RetrievalRequest(request_id="Q", queries=queries)])["Q"]
    }
    many_topic = {
        h.chunk.chunk_id: h
        for h in retriever.search_many(
            [RetrievalRequest(request_id="Q", queries=queries, topic="NLP_LLM")]
        )["Q"]
    }
    many_common = set(many_none) & set(many_topic)
    assert "chunk_a" in many_common
    for cid in many_common:
        diff = many_topic[cid].rrf_score - many_none[cid].rrf_score
        if many_topic[cid].chunk.topic == "NLP_LLM":
            assert diff == pytest.approx(expected_boost)
        else:
            assert diff == pytest.approx(0.0)


def test_topic_boost_is_soft_and_keeps_off_topic_hits() -> None:
    """T5.2: boost mềm không lọc bỏ mẩu khác topic; cả x_off và y_on đều xuất hiện."""
    embedder = FakeEmbeddingClient(dimension=64)
    index = _make_loaded_index(_soft_boost_chunks(), embedder)
    retriever = BankRetriever(index, embedder, rrf_k=60, topic_boost_weight=1.0, top_k=10)

    hits = retriever.search("LoRA hạng thấp cập nhật ma trận", topic="DL_PyTorch")
    hit_ids = {h.chunk.chunk_id for h in hits}
    assert {"x_off", "y_on"} <= hit_ids


def test_topic_boost_weight_controls_relative_order() -> None:
    """T5.3: trọng số 0 để x_off thắng y_on; trọng số 3.0 đưa y_on lên trước x_off."""
    embedder = FakeEmbeddingClient(dimension=64)
    index = _make_loaded_index(_soft_boost_chunks(), embedder)
    query = "LoRA hạng thấp cập nhật ma trận"

    hits_zero = BankRetriever(index, embedder, rrf_k=60, topic_boost_weight=0.0, top_k=10).search(
        query, topic="DL_PyTorch"
    )
    ids_zero = [h.chunk.chunk_id for h in hits_zero]
    assert ids_zero.index("x_off") < ids_zero.index("y_on")

    hits_high = BankRetriever(index, embedder, rrf_k=60, topic_boost_weight=3.0, top_k=10).search(
        query, topic="DL_PyTorch"
    )
    ids_high = [h.chunk.chunk_id for h in hits_high]
    assert ids_high.index("y_on") < ids_high.index("x_off")


def test_zero_topic_boost_weight_matches_unboosted_search() -> None:
    """T5.4: topic_boost_weight=0 cho kết quả y hệt tra không topic với mọi topic."""
    embedder = FakeEmbeddingClient(dimension=64)
    index = _make_loaded_index(_sample_chunks(), embedder)
    retriever = BankRetriever(index, embedder, topic_boost_weight=0.0, top_k=10)

    baseline = retriever.search("LoRA fine-tuning", topic=None)
    for topic in ("NLP_LLM", "DL_PyTorch", "ML_Fundamentals", "Data_Pipeline", "Other"):
        assert retriever.search("LoRA fine-tuning", topic=topic) == baseline


def test_sparse_topic_falls_back_to_other_topics_to_fill_top_k() -> None:
    """T5.5: topic thưa chỉ có 1 mẩu vẫn trả đủ top_k=4 và đưa mẩu cùng topic lên đầu."""
    embedder = FakeEmbeddingClient(dimension=64)
    chunks = [
        _make_chunk("dp_1", topic="Data_Pipeline", embed_text="pipeline dữ liệu ETL cho mô hình"),
        _make_chunk("other_1", topic="NLP_LLM", embed_text="dữ liệu văn bản cho mô hình ngôn ngữ"),
        _make_chunk("other_2", topic="ML_Fundamentals", embed_text="chia tập dữ liệu tránh rò rỉ"),
        _make_chunk("other_3", topic="DL_PyTorch", embed_text="tải dữ liệu bằng DataLoader"),
        _make_chunk("other_4", topic="GenAI_RAG_Agents", embed_text="chỉ mục dữ liệu vector RAG"),
        _make_chunk("other_5", topic="Behavioral", embed_text="xử lý phản hồi dữ liệu sản phẩm"),
    ]
    retriever = BankRetriever(
        _make_loaded_index(chunks, embedder), embedder, topic_boost_weight=1.0, top_k=4
    )

    hits = retriever.search("dữ liệu pipeline", topic="Data_Pipeline", top_k=4)
    assert len(hits) == 4
    assert hits[0].chunk.chunk_id == "dp_1"
    assert any(h.chunk.topic != "Data_Pipeline" for h in hits[1:])


def test_none_topic_chunk_appears_without_boost() -> None:
    """T5.6: mẩu topic=None vẫn xuất hiện khi có topic lọc và không được cộng boost."""
    embedder = FakeEmbeddingClient(dimension=64)
    index = _make_loaded_index(_sample_chunks(), embedder)
    retriever = BankRetriever(index, embedder, topic_boost_weight=1.0, top_k=10)

    hits_none = {h.chunk.chunk_id: h for h in retriever.search("token embedding", topic=None)}
    hits_nlp = {h.chunk.chunk_id: h for h in retriever.search("token embedding", topic="NLP_LLM")}

    assert "chunk_f" in hits_none
    assert "chunk_f" in hits_nlp
    assert hits_nlp["chunk_f"].chunk.topic is None
    assert hits_nlp["chunk_f"].rrf_score == pytest.approx(hits_none["chunk_f"].rrf_score)


def test_topic_boost_weight_validation_and_settings_default() -> None:
    """T5.7: kiểm tra biên topic_boost_weight ở BankRetriever và Settings."""
    embedder = FakeEmbeddingClient(dimension=64)
    index = _make_loaded_index(_sample_chunks(), embedder)

    for bad_weight in (-0.1, float("nan"), float("inf")):
        with pytest.raises(ValueError):
            BankRetriever(index, embedder, topic_boost_weight=bad_weight)

    with pytest.raises(ValidationError):
        Settings(_env_file=None, rag_topic_boost_weight=3.5)

    with pytest.raises(ValidationError):
        Settings(_env_file=None, rag_topic_boost_weight=-0.1)

    assert Settings(_env_file=None).rag_topic_boost_weight == 1.0


def test_load_retriever_propagates_topic_boost_weight_setting(tmp_path: Path) -> None:
    """T5.8: load_retriever truyền settings.rag_topic_boost_weight vào BankRetriever."""
    embedder = FakeEmbeddingClient(dimension=64)
    settings = _make_settings(tmp_path, rag_topic_boost_weight=0.0)
    _write_sample_concepts(settings.concept_questions_path)
    build_index(settings, embedder, include_notes=False)

    retriever = load_retriever(settings, embedder)
    assert retriever.search("Data leakage", topic="DL_PyTorch") == retriever.search(
        "Data leakage", topic=None
    )
