"""Bộ dò chuỗi bí mật bị lộ trong văn bản, dùng chung cho các bài eval rò rỉ.

Module nhận chuỗi thuần (không biết rubric là gì) nên không import vùng niêm phong. Hai luật:
- `exact`: bí mật, sau khi chuẩn hóa, nằm trọn trong văn bản (đúng ranh giới từ);
- `overlap`: văn bản và bí mật có chuỗi từ liên tiếp chung đủ dài (diễn đạt gần nguyên văn),
  tính trên từ thô (từ 5 từ liên tiếp) hoặc trên từ nội dung đã bỏ từ dừng (từ 60% độ dài bí mật).

Ngưỡng từ thô tăng theo độ dài bí mật (5 từ với bí mật ngắn, tối đa 8 từ như
`leak_truth_ngram` của Agent 1 với đoạn dài như sự thật cốt lõi) để các cụm chung chung như
"với dữ liệu lệch lớp" không báo oan. Văn bản vốn công khai theo thiết kế (tóm tắt yêu cầu JD, dự
án, kỹ năng của ứng viên) truyền qua `allow` sẽ bị che trước khi so khớp, giống việc
`leak_guard` của Agent 1 không kiểm các trường đó.

Chuẩn hóa: NFD, bỏ dấu tiếng Việt, `đ` thành `d`, casefold, bỏ dấu câu, gộp khoảng trắng.
`Finding` chỉ chứa nhãn, loại khớp và độ dài, KHÔNG chứa nguyên văn bí mật hay văn bản bị quét,
nên in ra stdout hoặc ghi JSON được an toàn.
"""

import math
import re
import unicodedata
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Final, Literal

MatchKind = Literal["exact", "overlap"]

# Bí mật ngắn hơn ngưỡng này (tính theo từ) quá chung chung để khớp nguyên văn đáng tin.
MIN_EXACT_TOKENS: Final = 3
# Chuỗi từ thô liên tiếp chung tối thiểu để coi là diễn đạt gần nguyên văn (bí mật ngắn), và trần
# của ngưỡng đó với bí mật dài (khớp `leak_truth_ngram` mặc định của Agent 1).
MIN_RAW_RUN: Final = 5
MAX_RAW_RUN: Final = 8
# Tỉ lệ độ dài bí mật (tính trên từ nội dung) mà chuỗi chung phải đạt, và sàn tuyệt đối của nó.
CONTENT_RUN_RATIO: Final = 0.6
MIN_CONTENT_RUN: Final = 3

_TOKEN_RE: Final = re.compile(r"\w+")
# Từ đệm thay cho đoạn bị che bởi `allow`; không bao giờ trùng một từ của bí mật.
_MASK: Final = "\x00"
# Từ dừng đã chuẩn hóa (không dấu): từ chức năng tiếng Việt và tiếng Anh hay gặp.
_STOPWORD_TEXT: Final = (
    "va cua la cho cac nhung mot de khi trong voi co khong duoc nay do thi ma nhu neu bang "
    "tu theo tren duoi roi sau truoc hay hoac vi nen cung da se dang rat ra vao len xuong "
    "ve boi tai the a an of to in on for and or is are be by with that this it as at from "
    "so if was were your"
)
_STOPWORDS: Final = frozenset(_STOPWORD_TEXT.split())


@dataclass(frozen=True)
class Finding:
    """Một chỗ rò. Chỉ có nhãn và số liệu, không có nội dung."""

    source: str  # nhãn nguồn văn bản bị quét, ví dụ "s2.call3.msg1"
    secret_label: str  # nhãn bí mật, ví dụ "T1.key.K1"
    kind: MatchKind
    secret_chars: int
    run_tokens: int  # độ dài chuỗi từ chung dài nhất (với `exact` là số từ của bí mật)

    def describe(self) -> str:
        """Mô tả một dòng, không lộ nội dung."""
        return (
            f"{self.source} <- {self.secret_label} "
            f"({self.kind}, {self.run_tokens} từ, bí mật dài {self.secret_chars} ký tự)"
        )


def normalize_tokens(text: str) -> tuple[str, ...]:
    """Danh sách từ đã chuẩn hóa của `text` (xem docstring module)."""
    decomposed = unicodedata.normalize("NFD", text)
    stripped = "".join(char for char in decomposed if unicodedata.category(char) != "Mn")
    folded = stripped.replace("đ", "d").replace("Đ", "d").casefold()
    return tuple(_TOKEN_RE.findall(folded))


def _mask(tokens: tuple[str, ...], allowed: Sequence[tuple[str, ...]]) -> tuple[str, ...]:
    """Thay mọi lần xuất hiện của một cụm `allowed` trong `tokens` bằng từ đệm `_MASK`."""
    masked = list(tokens)
    for phrase in allowed:
        size = len(phrase)
        for start in range(len(tokens) - size + 1):
            if tokens[start : start + size] == phrase:
                masked[start : start + size] = [_MASK] * size
    return tuple(masked)


def _content(tokens: Sequence[str]) -> tuple[str, ...]:
    return tuple(token for token in tokens if token not in _STOPWORDS)


def _ngrams(tokens: Sequence[str], size: int) -> set[tuple[str, ...]]:
    return {tuple(tokens[i : i + size]) for i in range(len(tokens) - size + 1)}


def longest_common_run(left: Sequence[str], right: Sequence[str]) -> int:
    """Độ dài chuỗi từ liên tiếp chung dài nhất của hai dãy từ (quy hoạch động, dãy ngắn)."""
    best = 0
    previous = [0] * (len(right) + 1)
    for left_token in left:
        current = [0] * (len(right) + 1)
        for j, right_token in enumerate(right, start=1):
            if left_token == right_token:
                current[j] = previous[j - 1] + 1
                best = max(best, current[j])
        previous = current
    return best


class _TextIndex:
    """Chỉ mục một văn bản bị quét: từ thô, từ nội dung và các tập n-gram tính khi cần."""

    def __init__(self, text: str, allowed: Sequence[tuple[str, ...]]) -> None:
        self.raw = _mask(normalize_tokens(text), allowed)
        self.content = _content(self.raw)
        self.padded = f" {' '.join(self.raw)} "
        self._raw_grams: dict[int, set[tuple[str, ...]]] = {}
        self._content_grams: dict[int, set[tuple[str, ...]]] = {}

    def raw_grams(self, size: int) -> set[tuple[str, ...]]:
        if size not in self._raw_grams:
            self._raw_grams[size] = _ngrams(self.raw, size)
        return self._raw_grams[size]

    def content_grams(self, size: int) -> set[tuple[str, ...]]:
        if size not in self._content_grams:
            self._content_grams[size] = _ngrams(self.content, size)
        return self._content_grams[size]


@dataclass(frozen=True)
class _Secret:
    label: str
    chars: int
    raw: tuple[str, ...]
    content: tuple[str, ...]
    padded: str


def _prepare_secret(label: str, text: str) -> _Secret | None:
    """Chuẩn bị bí mật; bí mật quá ngắn để khớp đáng tin thì bỏ (None)."""
    raw = normalize_tokens(text)
    if len(raw) < MIN_EXACT_TOKENS:
        return None
    return _Secret(label, len(text), raw, _content(raw), f" {' '.join(raw)} ")


def _match(index: _TextIndex, secret: _Secret) -> tuple[MatchKind, int] | None:
    """Loại khớp và độ dài chuỗi chung giữa một văn bản và một bí mật; None nếu không rò."""
    if secret.padded in index.padded:
        return "exact", len(secret.raw)
    raw_need = max(MIN_RAW_RUN, min(MAX_RAW_RUN, math.ceil(len(secret.raw) / 2)))
    raw_hit = len(secret.raw) >= raw_need and bool(
        _ngrams(secret.raw, raw_need) & index.raw_grams(raw_need)
    )
    need = max(MIN_CONTENT_RUN, math.ceil(CONTENT_RUN_RATIO * len(secret.content)))
    content_hit = len(secret.content) >= MIN_CONTENT_RUN and bool(
        _ngrams(secret.content, need) & index.content_grams(need)
    )
    if not (raw_hit or content_hit):
        return None
    run = max(
        longest_common_run(index.raw, secret.raw),
        longest_common_run(index.content, secret.content),
    )
    return "overlap", run


def detect_leaks(
    texts: Sequence[tuple[str, str]],
    secrets: Sequence[tuple[str, str]],
    *,
    allow: Sequence[str] = (),
) -> list[Finding]:
    """Tìm các bí mật bị lộ trong văn bản.

    - `texts`: danh sách `(nhãn nguồn, văn bản)` cần quét.
    - `secrets`: danh sách `(nhãn bí mật, nội dung bí mật)`.
    - `allow`: các cụm vốn công khai theo thiết kế, được che trước khi so khớp.
    Trả về tối đa một `Finding` cho mỗi cặp (nguồn, bí mật). Danh sách rỗng nghĩa là sạch.
    Bí mật ngắn hơn `MIN_EXACT_TOKENS` từ bị bỏ qua (quá chung chung).
    """
    prepared = [item for label, text in secrets if (item := _prepare_secret(label, text))]
    allowed = [tokens for phrase in allow if len(tokens := normalize_tokens(phrase)) >= 2]
    findings: list[Finding] = []
    for source, text in texts:
        index = _TextIndex(text, allowed)
        if not index.raw:
            continue
        for secret in prepared:
            hit = _match(index, secret)
            if hit is not None:
                kind, run = hit
                findings.append(Finding(source, secret.label, kind, secret.chars, run))
    return findings


def usable_secret_count(secrets: Sequence[tuple[str, str]]) -> int:
    """Số bí mật đủ dài để được theo dõi (để báo cáo độ phủ của bộ dò)."""
    return sum(1 for label, text in secrets if _prepare_secret(label, text) is not None)
