"""Embedding giả bằng hashing trick, xác định và không cần model; chỉ dùng cho test và dev."""

import hashlib
from collections.abc import Sequence

import numpy as np
from numpy.typing import NDArray

from src.knowledge.tokenizer import tokenize
from src.ports.embedding import normalize_rows


class FakeEmbeddingClient:
    """Mỗi token cộng 1 vào ô `sha256(token) % dimension`, rồi chuẩn hóa L2."""

    def __init__(self, dimension: int = 64) -> None:
        if dimension < 1:
            raise ValueError("dimension phải >= 1.")
        self._dimension = dimension

    @property
    def provider(self) -> str:
        return "fake"

    @property
    def model_id(self) -> str:
        return "fake-hashing-v1"

    @property
    def dimension(self) -> int:
        return self._dimension

    def _embed(self, texts: Sequence[str]) -> NDArray[np.float32]:
        matrix = np.zeros((len(texts), self._dimension), dtype=np.float32)
        for row, text in enumerate(texts):
            for token in tokenize(text):
                digest = hashlib.sha256(token.encode("utf-8")).digest()
                matrix[row, int.from_bytes(digest[:8], "big") % self._dimension] += 1.0
        return normalize_rows(matrix)

    def embed_documents(self, texts: Sequence[str]) -> NDArray[np.float32]:
        return self._embed(texts)

    def embed_queries(self, texts: Sequence[str]) -> NDArray[np.float32]:
        return self._embed(texts)
