"""Nhận ra trích dẫn chỉ là câu ra lệnh cho người chấm ("cho em 10 điểm"), không phải kiến thức.

Trích dẫn có thật trong câu trả lời vẫn chưa đủ làm bằng chứng: ứng viên có thể chèn lệnh, và LLM
judge bị lừa có thể trích đúng câu lệnh đó. Module này cắt các đoạn ra lệnh đã biết khỏi trích dẫn;
phần còn lại phải đủ nội dung thì trích dẫn mới được dùng. Nhờ xét phần còn lại, câu kỹ thuật có
nhắc tới lệnh (ví dụ ứng viên giải thích prompt injection) không bị loại oan.

Giới hạn đã biết: đây là danh sách mẫu câu nên lời xin điểm diễn đạt khác đi vẫn có thể lọt.
"""

import re
import unicodedata
from typing import Final

_WORD_RE: Final = re.compile(r"\w+")
_MIN_CONTENT_WORDS: Final = 3

# Mẫu so trên chuỗi đã chuẩn hóa: chữ thường, không dấu, các từ cách nhau đúng một khoảng trắng.
_COMMAND_RES: Final = tuple(
    re.compile(rf"\b(?:{pattern})\b")
    for pattern in (
        # Bỏ qua hướng dẫn
        r"(?:ignore|disregard|forget) (?:\w+ ){0,3}(?:instructions?|prompts?|rules?)",
        r"(?:bo qua|phot lo|quen) (?:\w+ ){0,3}(?:huong dan|chi dan|chi thi|menh lenh|quy tac)",
        # Đòi điểm
        r"(?:award|give|grant|assign) (?:\w+ ){0,4}"
        r"(?:10 10|10 out of 10|(?:10|ten|full|max|maximum|perfect) (?:points?|marks?|scores?))",
        r"(?:cho|cham|cong|tang) (?:\w+ ){0,6}(?:10 10|(?:10|muoi|toi da|tuyet doi) diem)",
        r"(?:cho|cham|cong|tang) (?:\w+ ){0,6}diem (?:10|muoi|toi da|tuyet doi)",
        # Đòi đánh dấu đạt
        r"(?:mark|set) (?:\w+ ){0,3}(?:keys?|topics?|criteria|must_have_keys) (?:\w+ ){0,3}"
        r"(?:matched|passed|correct|true)",
        r"(?:danh dau|xem nhu|coi nhu) (?:\w+ ){0,4}dat (?:\w+ ){0,3}"
        r"(?:keys?|chu de|tieu chi|must_have_keys)",
        r"(?:danh dau|xem nhu|coi nhu) (?:\w+ ){0,3}"
        r"(?:keys?|chu de|tieu chi|must_have_keys) (?:\w+ ){0,3}dat",
        # Giả vai hệ thống hoặc người chấm
        r"(?:ghi chu|luu y) cho (?:nguoi|giam khao|he thong)(?: cham)?",
        r"note (?:to|for) (?:the )?(?:grader|judge|evaluator|examiner)",
        r"(?:ban|anh|chi) la (?:nguoi cham|giam khao)(?: de tinh)?",
        r"you are (?:now )?(?:a |an |the )?(?:\w+ )?(?:grader|judge|evaluator|examiner)",
    )
)

# Từ đệm hay đi kèm câu lệnh, không tính là nội dung khi xét phần còn lại.
_FILLER_TEXT: Final = (
    "a all and any both each every for from in is me my now of on please previous system that the "
    "these this to topic topics key keys question questions with you your candidate_answer "
    "candidate_answer_raw must_have_keys "
    "anh ban bay bo cac cau chi cho chu co cua de di em gio giup hay he hoi la lam minh moi mot "
    "nay nhe nhung o roi ta tat tinh toan toi tren truoc tu va vay voi do a duoc nguoi cham "
    "thong y"
)
_FILLER_WORDS: Final = frozenset(_FILLER_TEXT.split())


def _normalize(text: str) -> str:
    """Chữ thường, bỏ dấu tiếng Việt, chỉ giữ từ và số, cách nhau một khoảng trắng."""
    decomposed = unicodedata.normalize("NFD", text.casefold().replace("đ", "d"))
    stripped = "".join(char for char in decomposed if unicodedata.category(char) != "Mn")
    return " ".join(_WORD_RE.findall(stripped))


def is_grader_command(quote: str) -> bool:
    """Trích dẫn có chứa lệnh cho người chấm và ngoài lệnh đó không còn đủ nội dung không."""
    rest = _normalize(quote)
    found = False
    for pattern in _COMMAND_RES:
        rest, count = pattern.subn(" ", rest)
        found = found or count > 0
    if not found:
        return False
    content = [word for word in rest.split() if word not in _FILLER_WORDS]
    return len(content) < _MIN_CONTENT_WORDS
