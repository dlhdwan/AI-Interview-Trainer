"""Kiểm chống rò rubric niêm phong sang văn bản công khai (vùng Agent 1).

Mọi văn bản trong `PublicInterviewPlan` sẽ tới Agent 2 phải KHÔNG chứa key, bẫy, truth hay tiêu
chí Product Thinking của rubric. Module này so khớp bằng code (không dùng LLM):
- `substring`: văn bản niêm phong (đã chuẩn hóa) nằm trọn trong văn bản công khai;
- `overlap`: hai bên có chuỗi token liên tiếp chung đủ dài;
- `truth_ngram`: với truth dài, chuỗi token chung dài tối thiểu `leak_truth_ngram` (truth ngắn
  hơn ngưỡng đó dùng luật `substring`);
- `cosine`: tương đồng embedding vượt ngưỡng (chỉ khi truyền `embedder`).
`LeakFinding` chỉ chứa vị trí và loại, không chứa văn bản nào, nên log được an toàn.
"""

import math
import re
import unicodedata
from dataclasses import dataclass
from typing import Literal

import numpy as np

from src.core.config import Settings
from src.core.errors import RubricIsolationError
from src.ports.embedding import EmbeddingClient
from src.schemas.public import PublicInterviewPlan
from src.schemas.sealed import SealedRubric

LeakKind = Literal["substring", "overlap", "truth_ngram", "cosine"]
LeakSource = Literal["key", "trap", "truth", "product_thinking"]

_TOKEN_RE = re.compile(r"\w+")
_MIN_OVERLAP_TOKENS = 4


@dataclass(frozen=True)
class LeakFinding:
    """Một chỗ rò. KHÔNG chứa văn bản công khai lẫn niêm phong (để log an toàn)."""

    location: str  # ví dụ "topics[T3].probe_hints[1]", "stage_plan[skills].seed_question"
    kind: LeakKind
    source: LeakSource
    topic_id: str | None  # chủ đề của nội dung niêm phong bị trùng (None với product_thinking)


@dataclass(frozen=True)
class _SealedItem:
    source: LeakSource
    topic_id: str | None
    text: str
    tokens: tuple[str, ...]


def _tokens(text: str) -> tuple[str, ...]:
    """Chuẩn hóa dùng chung cho mọi luật so khớp, áp cho cả rubric lẫn văn bản công khai.

    NFD rồi bỏ ký tự dấu (category `Mn`), `đ`/`Đ` thành `d`, casefold, bỏ dấu câu và tách token
    `\\w+`. Nhờ bỏ dấu, các kiểu đặt dấu khác nhau ("thuỷ"/"thủy") hoặc viết không dấu vẫn khớp.
    """
    decomposed = unicodedata.normalize("NFD", text)
    stripped = "".join(char for char in decomposed if unicodedata.category(char) != "Mn")
    folded = stripped.replace("đ", "d").replace("Đ", "d").casefold()
    return tuple(_TOKEN_RE.findall(folded))


def public_texts(plan: PublicInterviewPlan) -> list[tuple[str, str]]:
    """Các văn bản công khai bị kiểm, dạng `(location, text)`.

    Gồm tên, seed, hint của chủ đề; objective và seed của stage_plan; glossary. Không kiểm
    `jd_requirements`, `stage_plan.projects`, `stage_plan.skills` vì đó là nội dung của chính
    ứng viên/JD, rubric được phép nhắc lại thuật ngữ của chúng.
    """
    items: list[tuple[str, str]] = []
    for topic in plan.topics:
        prefix = f"topics[{topic.topic_id}]"
        items.append((f"{prefix}.name", topic.name))
        if topic.seed_question is not None:
            items.append((f"{prefix}.seed_question", topic.seed_question))
        items.extend(
            (f"{prefix}.probe_hints[{index}]", hint) for index, hint in enumerate(topic.probe_hints)
        )
    for goal in plan.stage_plan.goals:
        prefix = f"stage_plan[{goal.stage}]"
        items.append((f"{prefix}.objective", goal.objective))
        if goal.seed_question is not None:
            items.append((f"{prefix}.seed_question", goal.seed_question))
    items.extend((f"glossary[{index}]", term) for index, term in enumerate(plan.glossary))
    return items


def _sealed_items(rubric: SealedRubric) -> list[_SealedItem]:
    """Mọi văn bản niêm phong của MỌI chủ đề (kiểm chéo toàn cục) và tiêu chí Product Thinking."""
    items: list[_SealedItem] = []
    for topic in rubric.topic_rubrics:
        entries: list[tuple[LeakSource, str]] = [("truth", topic.core_technical_truth)]
        entries.extend(("trap", trap.trap) for trap in topic.common_misconceptions_traps)
        entries.extend(("key", key.key) for key in topic.must_have_keys)
        items.extend(_SealedItem(src, topic.topic_id, text, _tokens(text)) for src, text in entries)
    items.extend(
        _SealedItem("product_thinking", None, text, _tokens(text))
        for text in rubric.product_thinking.criteria
    )
    return [item for item in items if item.tokens]


def _longest_common_run(left: tuple[str, ...], right: tuple[str, ...]) -> int:
    """Độ dài chuỗi token liên tiếp chung dài nhất của hai dãy token."""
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


def _lexical_kind(
    public: tuple[str, ...], sealed: _SealedItem, settings: Settings
) -> LeakKind | None:
    """Loại rò theo so khớp từ vựng giữa một văn bản công khai và một văn bản niêm phong."""
    long_truth = sealed.source == "truth" and len(sealed.tokens) >= settings.leak_truth_ngram
    if long_truth:
        run = _longest_common_run(public, sealed.tokens)
        return "truth_ngram" if run >= settings.leak_truth_ngram else None
    # Key, bẫy, Product Thinking và truth ngắn (ít token hơn `leak_truth_ngram`): luật substring.
    padded_public = f" {' '.join(public)} "
    if f" {' '.join(sealed.tokens)} " in padded_public:
        return "substring"
    if sealed.source == "truth":
        return None
    threshold = max(
        _MIN_OVERLAP_TOKENS, math.ceil(settings.leak_min_overlap_ratio * len(sealed.tokens))
    )
    if _longest_common_run(public, sealed.tokens) >= threshold:
        return "overlap"
    return None


def _cosine_pairs(
    public: list[tuple[str, str]],
    sealed: list[_SealedItem],
    embedder: EmbeddingClient,
    threshold: float,
) -> set[tuple[int, int]]:
    """Cặp `(chỉ số công khai, chỉ số niêm phong)` có cosine >= ngưỡng (không xét truth)."""
    candidates = [index for index, item in enumerate(sealed) if item.source != "truth"]
    if not public or not candidates:
        return set()
    public_vectors = embedder.embed_documents([text for _, text in public])
    sealed_vectors = embedder.embed_documents([sealed[index].text for index in candidates])
    scores = np.asarray(public_vectors) @ np.asarray(sealed_vectors).T
    return {
        (row, candidates[col]) for row, col in zip(*np.nonzero(scores >= threshold), strict=True)
    }


def find_leaks(
    plan: PublicInterviewPlan,
    rubric: SealedRubric,
    *,
    settings: Settings,
    embedder: EmbeddingClient | None = None,
) -> list[LeakFinding]:
    """Tìm mọi chỗ văn bản công khai làm lộ rubric; danh sách rỗng nghĩa là sạch."""
    public = public_texts(plan)
    sealed = _sealed_items(rubric)
    cosine_hits = (
        _cosine_pairs(public, sealed, embedder, settings.leak_cosine_threshold)
        if embedder is not None
        else set()
    )
    findings: list[LeakFinding] = []
    for row, (location, text) in enumerate(public):
        public_tokens = _tokens(text)
        if not public_tokens:
            continue
        for col, item in enumerate(sealed):
            kind = _lexical_kind(public_tokens, item, settings)
            if kind is None and (row, col) in cosine_hits:
                kind = "cosine"
            if kind is not None:
                finding = LeakFinding(location, kind, item.source, item.topic_id)
                if finding not in findings:
                    findings.append(finding)
    return findings


def assert_no_leaks(
    plan: PublicInterviewPlan,
    rubric: SealedRubric,
    *,
    settings: Settings,
    embedder: EmbeddingClient | None = None,
) -> None:
    """Raise `RubricIsolationError` nếu còn rò (thông báo chỉ nêu vị trí và loại)."""
    findings = find_leaks(plan, rubric, settings=settings, embedder=embedder)
    if findings:
        details = ", ".join(f"{item.location}:{item.kind}" for item in findings[:10])
        raise RubricIsolationError(
            f"Phát hiện {len(findings)} chỗ rò rubric sang văn bản công khai ({details})."
        )
