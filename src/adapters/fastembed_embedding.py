"""Embedding local bằng fastembed (ONNX Runtime, không PyTorch, không gọi API ngoài)."""

import logging
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Any

import numpy as np
from numpy.typing import NDArray

from src.core.errors import ConfigurationError, ExternalProviderError
from src.ports.embedding import normalize_rows

logger = logging.getLogger(__name__)

_E5_PREFIX = "intfloat/multilingual-e5"


def _supported_dimension(model_name: str) -> int:
    """Lấy số chiều từ metadata của fastembed, không tải model."""
    from fastembed import TextEmbedding

    for entry in TextEmbedding.list_supported_models():
        if entry["model"] == model_name:
            return int(entry["dim"])
    raise ConfigurationError(f"Model embedding '{model_name}' không có trong danh sách fastembed.")


class FastEmbedEmbeddingClient:
    """Adapter fastembed; model chỉ được nạp ở lần embed đầu tiên."""

    def __init__(
        self,
        model_name: str,
        *,
        cache_dir: Path | None = None,
        batch_size: int = 32,
        model_factory: Callable[..., Any] | None = None,
    ) -> None:
        self._model_name = model_name
        self._cache_dir = cache_dir
        self._batch_size = batch_size
        self._model_factory = model_factory
        self._model: Any | None = None
        self._dimension = _supported_dimension(model_name)
        self._use_e5_prefix = model_name.startswith(_E5_PREFIX)

    @property
    def provider(self) -> str:
        return "fastembed"

    @property
    def model_id(self) -> str:
        return self._model_name

    @property
    def dimension(self) -> int:
        return self._dimension

    def _load_model(self) -> Any:
        if self._model is None:
            factory = self._model_factory
            if factory is None:
                from fastembed import TextEmbedding

                factory = TextEmbedding
            try:
                self._model = factory(
                    model_name=self._model_name,
                    cache_dir=str(self._cache_dir) if self._cache_dir else None,
                )
            except Exception as exc:
                raise ExternalProviderError("Không nạp được model embedding") from exc
        return self._model

    def _embed(self, texts: Sequence[str], prefix: str) -> NDArray[np.float32]:
        if len(texts) == 0:
            return np.zeros((0, self._dimension), dtype=np.float32)
        payload = [f"{prefix}{text}" for text in texts]
        model = self._load_model()
        try:
            vectors = np.asarray(
                list(model.embed(payload, batch_size=self._batch_size)), dtype=np.float32
            )
        except Exception as exc:
            raise ExternalProviderError("Lỗi khi tạo embedding") from exc
        logger.info("Đã tạo embedding cho %d văn bản (dim=%d)", len(payload), self._dimension)
        return normalize_rows(vectors)

    def embed_documents(self, texts: Sequence[str]) -> NDArray[np.float32]:
        return self._embed(texts, "passage: " if self._use_e5_prefix else "")

    def embed_queries(self, texts: Sequence[str]) -> NDArray[np.float32]:
        return self._embed(texts, "query: " if self._use_e5_prefix else "")
