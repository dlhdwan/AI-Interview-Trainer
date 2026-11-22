"""Port embedding: hợp đồng chung cho mọi adapter tạo vector ngữ nghĩa.

Hợp đồng cho mọi adapter:
- `texts` rỗng thì trả mảng `(0, dimension)`.
- Kết quả là `float32`, mỗi dòng đã chuẩn hóa L2 (vector 0 giữ nguyên 0).
- Không log nội dung text.
"""

from collections.abc import Sequence
from typing import Protocol

import numpy as np
from numpy.typing import NDArray


class EmbeddingClient(Protocol):
    """Tạo embedding cho tài liệu và truy vấn (hai hàm riêng vì e5 cần tiền tố khác nhau)."""

    @property
    def provider(self) -> str:
        """Tên provider (ví dụ `fastembed`, `fake`)."""
        ...

    @property
    def model_id(self) -> str:
        """Định danh model, ghi vào manifest của index."""
        ...

    @property
    def dimension(self) -> int:
        """Số chiều vector."""
        ...

    def embed_documents(self, texts: Sequence[str]) -> NDArray[np.float32]:
        """Embedding cho mẩu tài liệu; shape `(n, d)`, chuẩn L2 = 1."""
        ...

    def embed_queries(self, texts: Sequence[str]) -> NDArray[np.float32]:
        """Embedding cho truy vấn; shape `(n, d)`, chuẩn L2 = 1."""
        ...


def normalize_rows(matrix: NDArray[np.floating]) -> NDArray[np.float32]:
    """Ép về float32 và chuẩn hóa L2 từng dòng; dòng toàn 0 giữ nguyên 0."""
    array = np.asarray(matrix, dtype=np.float32)
    norms = np.linalg.norm(array, axis=1, keepdims=True)
    safe = np.where(norms > 0, norms, 1.0).astype(np.float32)
    return (array / safe).astype(np.float32)
