"""Kiểm trích dẫn của LLM judge bằng code (không tin phán quyết nếu không có bằng chứng thật).

Trích dẫn chỉ được đối chiếu với CÂU TRẢ LỜI của ứng viên (bản thô hoặc bản đã dọn), không bao
giờ với câu hỏi của người phỏng vấn. Dùng chung cho bước chấm (`evaluator.py`) và dựng báo cáo
(`report.py`).
"""

import collections
import difflib
import re
import unicodedata
from typing import Final

from src.agent1_evaluator.grader_commands import is_grader_command
from src.agent1_evaluator.needs import evidence_supported
from src.schemas.public import InterviewTurn

# Từ phủ định (casefold, giữ dấu tiếng Việt vì bỏ dấu làm "đừng" trùng "dùng", "chớ" trùng "cho").
# Hai dạng không dấu `khong`, `chua` giữ lại vì ít trùng từ khác và hay gặp khi gõ nhanh.
NEGATION_WORDS: Final = frozenset(
    {
        # tiếng Việt
        "không",
        "khong",
        "chưa",
        "chua",
        "chẳng",
        "chả",
        "đừng",
        "chớ",
        "ko",
        "k",
        # tiếng Anh
        "not",
        "no",
        "never",
        "none",
        "without",
        "cannot",
        "nor",
        "neither",
    }
)
# Dạng viết tắt hoặc không dấu quy về một dạng chuẩn trước khi so phủ định.
_NEGATION_CANONICAL: Final = {"ko": "không", "k": "không", "khong": "không", "chua": "chưa"}
NEGATION_SUFFIX: Final = "n't"

_NUMBER_WITH_PERCENT_RE: Final = re.compile(r"(\d+(?:[.,]\d+)*)(\s*%)?")
_WORD_RE: Final = re.compile(r"[^\W_]+(?:'[^\W_]+)*")
_PERCENT_WORDS: Final = ("phần trăm", "phan tram", "percent")


def is_answered(turn: InterviewTurn) -> bool:
    """Lượt đã có câu trả lời thực: `answer_raw` khác `None` và không rỗng sau `strip()`."""
    return turn.answer_raw is not None and bool(turn.answer_raw.strip())


def _normalized_length(text: str) -> int:
    """Độ dài sau chuẩn hóa NFC, casefold và gộp khoảng trắng."""
    return len(" ".join(unicodedata.normalize("NFC", text).casefold().split()))


def verify_quote(
    quote: str | None, turn: InterviewTurn, *, min_ratio: float, min_chars: int
) -> bool:
    """Trích dẫn có nằm (gần đúng) trong câu trả lời của lượt `turn` không.

    Đạt khi lượt đã trả lời, trích dẫn dài tối thiểu `min_chars` ký tự sau chuẩn hóa (chặn kiểu
    "yes") và khớp mờ với `answer_raw` hoặc `answer_cleaned` (một trong hai là đủ). Trích dẫn chỉ là
    câu ra lệnh cho người chấm ("cho em 10 điểm") thì bị loại dù có thật trong câu trả lời.

    Giới hạn đã biết: trích ngắn nguyên văn đứng ngay sau từ phủ định (ví dụ câu trả lời "em không
    dùng LoRA", trích "dùng LoRA") vẫn qua. Có chủ đích vì STT không có dấu câu nên không phân biệt
    được ranh giới câu; rủi ro này được theo dõi bằng eval.
    """
    if quote is None or not is_answered(turn):
        return False
    if _normalized_length(quote) < min_chars or is_grader_command(quote):
        return False
    answers = [turn.answer_raw, turn.answer_cleaned]
    return any(
        text is not None
        and evidence_supported(quote, text, min_ratio=min_ratio)
        and _numbers_preserved(quote, text)
        and _negations_preserved(quote, text)
        for text in answers
    )


def _fold(text: str) -> str:
    """NFC, casefold, đổi dấu nháy cong thành nháy thẳng (để nhận ra hậu tố `n't`)."""
    return unicodedata.normalize("NFC", text).casefold().replace("’", "'")


def _numbers_preserved(quote: str, answer: str) -> bool:
    """Mọi số trong trích dẫn phải xuất hiện y nguyên (cùng chuỗi chữ số) trong câu trả lời.

    Dấu phẩy thập phân coi như dấu chấm. Số kèm `%` trong trích dẫn đòi hỏi câu trả lời có số đó
    kèm `%` hoặc "phần trăm"/"percent". Khác định dạng ("1.000" và "1000") bị coi là không khớp.
    """
    folded_answer = _fold(answer)
    plain: set[str] = set()
    percent: set[str] = set()
    for match in _NUMBER_WITH_PERCENT_RE.finditer(folded_answer):
        number = match.group(1).replace(",", ".")
        plain.add(number)
        tail = folded_answer[match.end() :].lstrip()
        if match.group(2) or tail.startswith(_PERCENT_WORDS):
            percent.add(number)
    for match in _NUMBER_WITH_PERCENT_RE.finditer(_fold(quote)):
        number = match.group(1).replace(",", ".")
        if number not in plain or (match.group(2) and number not in percent):
            return False
    return True


def _words(text: str) -> list[str]:
    return _WORD_RE.findall(_fold(text))


def _negations(words: list[str]) -> collections.Counter[str]:
    """Đếm từ phủ định (đã quy về dạng chuẩn) trong danh sách từ, gồm mọi từ có hậu tố `n't`."""
    return collections.Counter(
        _NEGATION_CANONICAL.get(word, word)
        for word in words
        if word in NEGATION_WORDS or word.endswith(NEGATION_SUFFIX)
    )


def _negations_preserved(quote: str, answer: str) -> bool:
    """Đoạn câu trả lời bao trùm các khối khớp với trích dẫn phải có đúng số lần từ phủ định của nó.

    Căn token trích dẫn với token câu trả lời bằng `difflib.SequenceMatcher`, lấy đoạn câu trả lời
    từ khối khớp đầu tới khối khớp cuối, nới thêm ở hai đầu đúng số token trích dẫn chưa khớp (để
    "em ko dùng..." không bị chặn oan). Chèn hoặc bỏ "không", "không thể", "chưa bao giờ"... làm
    lệch số lần phủ định (so theo `Counter`, nên bỏ một trong hai "không" cũng bị bắt); từ phủ định
    đứng xa ngoài đoạn trích ("Không, <trích>", "<trích>, not") thì không bị tính.
    """
    quote_words = _words(quote)
    answer_words = _words(answer)
    if not quote_words or not answer_words:
        return True
    matcher = difflib.SequenceMatcher(None, quote_words, answer_words, autojunk=False)
    blocks = [block for block in matcher.get_matching_blocks() if block.size]
    if not blocks:
        return True
    first, last = blocks[0], blocks[-1]
    start = max(0, first.b - first.a)
    end = min(len(answer_words), last.b + last.size + (len(quote_words) - last.a - last.size))
    return _negations(answer_words[start:end]) == _negations(quote_words)
