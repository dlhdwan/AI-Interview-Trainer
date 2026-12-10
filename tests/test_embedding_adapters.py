"""Unit tests cho các adapter embedding và factory trong `src.adapters`."""

import threading
import time
from collections.abc import Iterable, Iterator
from concurrent.futures import ThreadPoolExecutor
from typing import Any

import numpy as np
import pytest
from fastembed import TextEmbedding
from pydantic import ValidationError

from src.adapters.embedding_factory import build_embedding_client
from src.adapters.fake_embedding import FakeEmbeddingClient
from src.adapters.fastembed_embedding import (
    _CUSTOM_MODELS,
    FastEmbedEmbeddingClient,
    _ensure_custom_model_registered,
)
from src.core.config import Settings
from src.core.errors import ConfigurationError, ExternalProviderError


def _cosine(vec_a: np.ndarray, vec_b: np.ndarray) -> float:
    """Tính tích vô hướng (cosine cho vector đã chuẩn hóa L2)."""
    return float(np.dot(vec_a, vec_b))


class _RecordingEmbedModelStub:
    """Stub thay thế fastembed.TextEmbedding để ghi lại văn bản và trả vector chưa chuẩn hóa."""

    def __init__(self, dim: int, recorded: list[list[str]]) -> None:
        self._dim = dim
        self._recorded = recorded

    def embed(
        self,
        documents: Iterable[str],
        batch_size: int = 32,
        **_kwargs: Any,
    ) -> Iterator[np.ndarray]:
        _ = batch_size
        batch = list(documents)
        self._recorded.append(batch)
        for _text in batch:
            vec = np.zeros(self._dim, dtype=np.float64)
            vec[0] = 3.0
            vec[1] = 4.0
            yield vec


def test_fake_embedding_shape_dtype_norm_and_determinism() -> None:
    """FakeEmbeddingClient trả về float32 shape (n, 64), chuẩn L2=1 và xác định."""
    client = FakeEmbeddingClient(dimension=64)

    assert client.provider == "fake"
    assert client.model_id == "fake-hashing-v1"
    assert client.dimension == 64

    vecs1 = client.embed_documents(["data leakage", "overfitting"])
    vecs2 = client.embed_documents(["data leakage", "overfitting"])
    query_vecs = client.embed_queries(["data leakage", "overfitting"])

    assert vecs1.shape == (2, 64)
    assert vecs1.dtype == np.float32
    norms = np.linalg.norm(vecs1, axis=1)
    assert np.allclose(norms, 1.0, atol=1e-5)
    assert np.array_equal(vecs1, vecs2)
    assert np.array_equal(vecs1, query_vecs)


def test_fake_embedding_similarity_and_empty_edge_cases() -> None:
    """Văn bản trùng từ có cosine cao hơn; danh sách rỗng hoặc text rỗng không sinh NaN."""
    client = FakeEmbeddingClient(dimension=64)

    vecs = client.embed_documents(["data leakage", "data leakage là gì", "pizza"])
    assert _cosine(vecs[0], vecs[1]) > _cosine(vecs[0], vecs[2])

    empty_list_vecs = client.embed_documents([])
    assert empty_list_vecs.shape == (0, 64)
    assert empty_list_vecs.dtype == np.float32

    empty_text_vecs = client.embed_documents(["", "!!!"])
    assert empty_text_vecs.shape == (2, 64)
    assert empty_text_vecs.dtype == np.float32
    assert not np.isnan(empty_text_vecs).any()
    assert np.all(empty_text_vecs == 0.0)


def test_fastembed_client_lazy_loads_and_normalizes_float32() -> None:
    """FastEmbedEmbeddingClient nạp model lười, ép float32 và tự chuẩn hóa L2."""
    calls: list[dict[str, Any]] = []
    recorded: list[list[str]] = []

    def stub_factory(**kwargs: Any) -> _RecordingEmbedModelStub:
        calls.append(kwargs)
        return _RecordingEmbedModelStub(dim=client.dimension, recorded=recorded)

    model_name = "sentence-transformers/paraphrase-multilingual-mpnet-base-v2"
    client = FastEmbedEmbeddingClient(model_name, model_factory=stub_factory)

    # Chưa gọi factory trước lần embed đầu tiên, nhưng dimension vẫn lấy được từ metadata
    assert client.dimension > 0
    assert len(calls) == 0

    docs = client.embed_documents(["x"])
    queries = client.embed_queries(["x"])

    assert len(calls) == 1
    assert recorded == [["x"], ["x"]]
    assert docs.shape == (1, client.dimension)
    assert docs.dtype == np.float32
    assert np.allclose(np.linalg.norm(docs, axis=1), 1.0, atol=1e-5)
    assert np.allclose(docs[0, :2], [0.6, 0.8], atol=1e-5)
    assert queries.dtype == np.float32


def test_fastembed_client_applies_e5_prefixes_for_documents_and_queries() -> None:
    """Model họ intfloat/multilingual-e5 nhận tiền tố 'passage: ' và 'query: '."""
    recorded: list[list[str]] = []

    def stub_factory(**_kwargs: Any) -> _RecordingEmbedModelStub:
        return _RecordingEmbedModelStub(dim=client.dimension, recorded=recorded)

    client = FastEmbedEmbeddingClient("intfloat/multilingual-e5-large", model_factory=stub_factory)
    client.embed_documents(["x"])
    client.embed_queries(["x"])

    assert recorded == [["passage: x"], ["query: x"]]


def test_fastembed_client_empty_input_returns_zero_rows() -> None:
    """Truyền danh sách rỗng trả về mảng shape (0, dim) dtype float32."""
    calls = 0

    def stub_factory(**_kwargs: Any) -> _RecordingEmbedModelStub:
        nonlocal calls
        calls += 1
        return _RecordingEmbedModelStub(dim=client.dimension, recorded=[])

    client = FastEmbedEmbeddingClient(
        "sentence-transformers/paraphrase-multilingual-mpnet-base-v2",
        model_factory=stub_factory,
    )
    out = client.embed_documents([])

    assert out.shape == (0, client.dimension)
    assert out.dtype == np.float32
    assert calls == 0


def test_fastembed_client_wraps_provider_errors_without_leaking_text() -> None:
    """Lỗi khi tải hoặc chạy model bọc thành ExternalProviderError và không lộ nội dung text."""
    secret_input = "noi-dung-nhay-cam-khong-duoc-lo"

    def broken_factory(**_kwargs: Any) -> Any:
        raise RuntimeError(f"download failed for {secret_input}")

    client = FastEmbedEmbeddingClient(
        "sentence-transformers/paraphrase-multilingual-mpnet-base-v2",
        model_factory=broken_factory,
    )

    with pytest.raises(ExternalProviderError) as exc_info:
        client.embed_documents([secret_input])

    assert secret_input not in str(exc_info.value)


def test_fastembed_client_rejects_unsupported_model() -> None:
    """Model không thuộc danh sách hỗ trợ của fastembed báo ConfigurationError."""
    with pytest.raises(ConfigurationError):
        FastEmbedEmbeddingClient("unsupported-org/nonexistent-embedding-model-xyz")


def test_build_embedding_client_factory_and_production_guard() -> None:
    """Factory chọn đúng adapter theo settings; cấm unconfigured và cấm fake ở production."""
    fake_client = build_embedding_client(Settings(_env_file=None, embedding_provider="fake"))
    assert isinstance(fake_client, FakeEmbeddingClient)

    fast_client = build_embedding_client(Settings(_env_file=None, embedding_provider="fastembed"))
    assert isinstance(fast_client, FastEmbedEmbeddingClient)

    with pytest.raises(ConfigurationError):
        build_embedding_client(Settings(_env_file=None, embedding_provider="unconfigured"))

    with pytest.raises(ValidationError):
        Settings(_env_file=None, app_env="production", embedding_provider="fake")


def _fail_if_loaded(**_kwargs: Any) -> Any:
    """Factory giả làm fail test ngay lập tức nếu client cố nạp model thật."""
    pytest.fail("Không được phép nạp model trong bước chỉ kiểm tra metadata.")


@pytest.mark.parametrize("model_name", ["Xenova/bge-m3", "BAAI/bge-m3"])
def test_fastembed_bge_m3_metadata_and_lazy_load(model_name: str) -> None:
    """Client BGE-M3 (INT8 và FP32) trả đúng metadata 1024 chiều mà chưa gọi model_factory."""
    client = FastEmbedEmbeddingClient(model_name, model_factory=_fail_if_loaded)

    assert client.dimension == 1024
    assert client.model_id == model_name
    assert client.provider == "fastembed"


@pytest.mark.parametrize("model_name", ["Xenova/bge-m3", "BAAI/bge-m3"])
def test_fastembed_bge_m3_registers_single_supported_model_entry(model_name: str) -> None:
    """Sau khi tạo client, fastembed liệt kê đúng một mục BGE-M3 với dim 1024."""
    FastEmbedEmbeddingClient(model_name, model_factory=_fail_if_loaded)

    matches = [
        entry for entry in TextEmbedding.list_supported_models() if entry["model"] == model_name
    ]
    assert len(matches) == 1
    assert int(matches[0]["dim"]) == 1024


@pytest.mark.parametrize("model_name", ["Xenova/bge-m3", "BAAI/bge-m3"])
def test_fastembed_bge_m3_repeated_registration_is_idempotent(model_name: str) -> None:
    """Đăng ký lặp lại BGE-M3 nhiều lần không raise và không tạo mục trùng."""
    FastEmbedEmbeddingClient(model_name, model_factory=_fail_if_loaded)
    FastEmbedEmbeddingClient(model_name, model_factory=_fail_if_loaded)
    _ensure_custom_model_registered(model_name)
    _ensure_custom_model_registered(model_name)

    matches = [
        entry for entry in TextEmbedding.list_supported_models() if entry["model"] == model_name
    ]
    assert len(matches) == 1
    assert int(matches[0]["dim"]) == 1024


def test_fastembed_ensure_custom_model_registered_ignores_non_custom_model() -> None:
    """_ensure_custom_model_registered bỏ qua model không nằm trong _CUSTOM_MODELS."""
    builtin_model = "sentence-transformers/paraphrase-multilingual-mpnet-base-v2"
    assert builtin_model not in _CUSTOM_MODELS

    before = list(TextEmbedding.list_supported_models())
    _ensure_custom_model_registered(builtin_model)
    after = TextEmbedding.list_supported_models()

    assert after == before


@pytest.mark.parametrize("model_name", ["Xenova/bge-m3", "BAAI/bge-m3"])
def test_fastembed_bge_m3_embeds_without_e5_prefix_and_l2_normalizes(model_name: str) -> None:
    """BGE-M3 không thêm tiền tố e5 và chuẩn hóa L2 đầu ra với shape (n, 1024)."""
    recorded: list[list[str]] = []

    def stub_factory(**_kwargs: Any) -> _RecordingEmbedModelStub:
        return _RecordingEmbedModelStub(dim=1024, recorded=recorded)

    client = FastEmbedEmbeddingClient(model_name, model_factory=stub_factory)
    docs = client.embed_documents(["rò rỉ dữ liệu", "overfitting"])
    queries = client.embed_queries(["data leakage", "bias variance"])

    assert recorded == [
        ["rò rỉ dữ liệu", "overfitting"],
        ["data leakage", "bias variance"],
    ]
    for vectors in (docs, queries):
        assert vectors.shape == (2, 1024)
        assert vectors.dtype == np.float32
        assert np.allclose(np.linalg.norm(vectors, axis=1), 1.0, atol=1e-5)
        assert np.allclose(vectors[:, :2], [0.6, 0.8], atol=1e-5)


def test_fastembed_unknown_model_outside_custom_models_raises_configuration_error() -> None:
    """Model lạ không có trong fastembed và _CUSTOM_MODELS báo ConfigurationError."""
    unknown_model = "unsupported-org/nonexistent-custom-model-999"
    assert unknown_model not in _CUSTOM_MODELS

    with pytest.raises(ConfigurationError):
        FastEmbedEmbeddingClient(unknown_model, model_factory=_fail_if_loaded)


@pytest.mark.integration
def test_fastembed_real_model_cross_lingual_similarity() -> None:
    """Kiểm thử tích hợp với model thật: cặp đồng nghĩa Việt-Anh gần hơn cặp không liên quan."""
    client = FastEmbedEmbeddingClient("sentence-transformers/paraphrase-multilingual-mpnet-base-v2")
    vectors = client.embed_documents(
        [
            "rò rỉ dữ liệu",
            "data leakage",
            "công thức làm bánh pizza",
        ]
    )

    assert _cosine(vectors[0], vectors[1]) > _cosine(vectors[0], vectors[2])


def test_fastembed_load_model_concurrent_threads_loads_once() -> None:
    """_load_model và embed_queries gọi đồng thời từ nhiều thread chỉ nạp model đúng 1 lần."""
    model_name = "sentence-transformers/paraphrase-multilingual-mpnet-base-v2"
    workers = 8

    count_lock = threading.Lock()
    load_count_1 = 0
    recorded_1: list[list[str]] = []

    def _slow_factory_1(**_kwargs: Any) -> _RecordingEmbedModelStub:
        nonlocal load_count_1
        time.sleep(0.05)
        with count_lock:
            load_count_1 += 1
        return _RecordingEmbedModelStub(dim=client_1.dimension, recorded=recorded_1)

    client_1 = FastEmbedEmbeddingClient(model_name, model_factory=_slow_factory_1)
    barrier_1 = threading.Barrier(workers)

    def _call_load() -> Any:
        barrier_1.wait(timeout=5.0)
        return client_1._load_model()

    with ThreadPoolExecutor(max_workers=workers) as pool:
        models = list(pool.map(lambda _: _call_load(), range(workers)))

    assert load_count_1 == 1
    assert len({id(model) for model in models}) == 1

    load_count_2 = 0
    recorded_2: list[list[str]] = []

    def _slow_factory_2(**_kwargs: Any) -> _RecordingEmbedModelStub:
        nonlocal load_count_2
        time.sleep(0.05)
        with count_lock:
            load_count_2 += 1
        return _RecordingEmbedModelStub(dim=client_2.dimension, recorded=recorded_2)

    client_2 = FastEmbedEmbeddingClient(model_name, model_factory=_slow_factory_2)
    barrier_2 = threading.Barrier(workers)

    def _call_embed() -> np.ndarray:
        barrier_2.wait(timeout=5.0)
        return client_2.embed_queries(["data leakage"])

    with ThreadPoolExecutor(max_workers=workers) as pool:
        outputs = list(pool.map(lambda _: _call_embed(), range(workers)))

    assert load_count_2 == 1
    for vec in outputs:
        assert vec.shape == (1, client_2.dimension)
