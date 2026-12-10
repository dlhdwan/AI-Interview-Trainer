"""Ẩn PII và thuộc tính nhạy cảm bằng code cục bộ (regex + từ điển + heuristic).

Chạy trước khi dữ liệu tới LLM, log hoặc nơi lưu trữ. Không dùng NER nặng: NER (Presidio...)
có thể cắm sau qua `NameDetector` mà không phải sửa lớp `PiiRedactor`.

Quyết định thiết kế (để test và người dùng tra cứu):
- Chạy cả luật tiếng Việt lẫn tiếng Anh trên mọi văn bản (code-switching).
- Ngày sinh: giữ từ khóa, chỉ thay phần ngày (`sinh năm [DOB]`). Giới tính: giữ từ khóa, chỉ
  thay giá trị (`Giới tính: [GENDER]`). Tuổi: thay cả cụm (`22 tuổi` thành `[AGE]`).
- Tên quốc gia (Việt Nam...) không bị ẩn; tỉnh/thành bị ẩn.
- Thuật ngữ kỹ thuật (và `protected_terms`) chỉ chặn bộ dò heuristic (NAME, LOCATION, SCHOOL)
  khi span nằm trọn trong thuật ngữ đó; bộ dò regex (EMAIL, PHONE, URL, DOB) không bị chặn.
- Span chồng nhau được gộp thành một span (hợp), nhãn lấy theo ưu tiên
  EMAIL > URL > PHONE > DOB > SCHOOL > LOCATION > NAME > AGE > GENDER.
- Tên người dò không phân biệt hoa/thường: Title Case, VIẾT HOA, và viết thường khi có họ Việt
  hoặc câu dẫn rõ ("em tên là ...", "họ và tên: ...").
- Ký tự vô hình giữa hai chữ cái được dò trên cả bản "xóa" lẫn bản "thay bằng dấu cách"
  (xem `normalize_text_variants`); span của bản thứ hai được ánh xạ về bản chính.
- Idempotent, không đụng nhãn `[XXX]` đã có, không log gì, text rỗng trả kết quả rỗng.
"""

import re
from collections import Counter
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import date
from functools import lru_cache
from typing import Final, Literal, Protocol

from src.intake.pii_lexicon import (
    ADMIN_WORDS,
    CV_REFERENCE_HEADINGS_FOLDED,
    CV_SECTION_HEADINGS_FOLDED,
    CV_TITLE_LINES_FOLDED,
    NAME_BREAK_WORDS_FOLDED,
    NAME_STOPWORDS_FOLDED,
    NOT_NAME_PHRASES_FOLDED,
    SCHOOL_ACRONYMS,
    SCHOOL_KEYWORDS_VI,
    SCHOOL_NAMES,
    SCHOOL_STOPWORDS_VI,
    STREET_WORDS,
    VN_PROVINCES_AND_CITIES,
    VN_SURNAMES_NEED_MORE_FOLDED,
    VN_SURNAMES_UNAMBIGUOUS_FOLDED,
)
from src.intake.tech_terms import TECH_TERMS, build_terms_pattern, is_tech_term
from src.intake.validators import normalize_text_variants

PiiLabel = Literal["EMAIL", "PHONE", "URL", "NAME", "SCHOOL", "LOCATION", "GENDER", "AGE", "DOB"]
RedactionSource = Literal["free_text", "cv", "answer"]

_PRIORITY: Final[dict[str, int]] = {
    "EMAIL": 0,
    "URL": 1,
    "PHONE": 2,
    "DOB": 3,
    "SCHOOL": 4,
    "LOCATION": 5,
    "NAME": 6,
    "AGE": 7,
    "GENDER": 8,
}
_HEURISTIC_LABELS: Final[frozenset[str]] = frozenset({"NAME", "LOCATION", "SCHOOL"})


@dataclass(frozen=True)
class PiiSpan:
    """Một đoạn PII `[start, end)` trên văn bản đã chuẩn hóa."""

    start: int
    end: int
    label: PiiLabel


class NameDetector(Protocol):
    """Chỗ cắm NER: trả span NAME/LOCATION trên văn bản đã chuẩn hóa."""

    def find(self, text: str) -> Sequence[PiiSpan]:
        """Tìm các span trên `text`."""
        ...


@dataclass(frozen=True)
class RedactionResult:
    """Văn bản đã ẩn PII kèm số lần ẩn theo từng nhãn (chỉ nhãn có > 0)."""

    text: str
    counts: Mapping[PiiLabel, int]

    @property
    def total(self) -> int:
        """Tổng số span đã ẩn."""
        return sum(self.counts.values())


# --- Bảng ký tự tiếng Việt ---
_VI_UPPER: Final = "ÀÁẢÃẠĂẰẮẲẴẶÂẦẤẨẪẬĐÈÉẺẼẸÊỀẾỂỄỆÌÍỈĨỊÒÓỎÕỌÔỒỐỔỖỘƠỜỚỞỠỢÙÚỦŨỤƯỪỨỬỮỰỲÝỶỸỴ"
_UP: Final = "A-Z" + _VI_UPPER
_LO: Final = "a-z" + _VI_UPPER.lower()
_TITLE: Final = rf"[{_UP}][{_LO}]+"
_TITLE_WORD: Final = rf"{_TITLE}(?!\w)"
_TITLE_FULL_RE: Final = re.compile(_TITLE)
_CAPS_FULL_RE: Final = re.compile(rf"[{_UP}]{{2,}}")
_LOWER_FULL_RE: Final = re.compile(rf"[{_LO}]+")
_WORD_RE: Final = re.compile(r"[^\W\d_]+")


def _alternation(items: Iterable[str]) -> str:
    return "|".join(re.escape(item) for item in sorted(set(items), key=len, reverse=True))


# --- EMAIL ---
_EMAIL_RE: Final = re.compile(
    r"(?<![\w.%+\-])[\w.%+\-]+@[A-Za-z0-9\-]+(?:\.[A-Za-z0-9\-]+)*\.[A-Za-z]{2,}"
)

# --- URL ---
_URL_SCHEME_RE: Final = re.compile(r"(?<!\w)(?:https?://|www\.)[^\s<>\"']+", re.IGNORECASE)
_SOCIAL_DOMAINS: Final = (
    r"linkedin\.com|github\.com|gitlab\.com|facebook\.com|fb\.com|fb\.me|x\.com|twitter\.com|"
    r"instagram\.com|tiktok\.com|kaggle\.com|huggingface\.co|medium\.com|t\.me|zalo\.me|"
    r"behance\.net|leetcode\.com"
)
_URL_BARE_RE: Final = re.compile(
    rf"(?<![\w@.\-/])(?:[\w\-]+\.)?(?:{_SOCIAL_DOMAINS})/[^\s<>\"']+", re.IGNORECASE
)
_URL_TRAILING: Final = ".,;:!?)]}'\""

# --- PHONE ---
_PHONE_RE: Final = re.compile(
    r"(?<![\w.])(?:(?:(?:\(\+84\)|\+84|\(84\)|0084)[ \t.\-]?|84[ \t\-]?)(?:\(0\)[ \t.\-]?)?|0)"
    r"[235789](?:(?:[ \t.\-]|\n)?\d){8,9}(?!\d)"
)

# --- DOB ---
_DOB_TRIGGERS: Final = (
    r"ngày\s+sinh|sinh\s+ngày|sinh\s+năm|năm\s+sinh|sinh\s+tháng|d\.o\.b|dob"
    r"|date\s+of\s+birth|birth[ ]*date|birthday|born\s+on|born\s+in|born"
)
_MONTH_EN: Final = (
    r"(?:january|february|march|april|may|june|july|august|september|october|november|december"
    r"|jan|feb|mar|apr|jun|jul|aug|sept|sep|oct|nov|dec)(?![a-z])\.?"
)
# Dấu ngăn giữa các thành phần ngày: dấu cách, `-`, `.`, `/`, và dấu phẩy trước năm.
_DOB_SEP: Final = r"(?:[ ]+(?:[\-./][ ]*)?|[\-./][ ]*)"
_DOB_YEAR_SEP: Final = r"[ ]*(?:[,\-./][ ]*)?"
_DOB_VALUE: Final = (
    rf"(?:\d{{1,2}}(?:st|nd|rd|th)?{_DOB_SEP}(?:of[ ]+)?{_MONTH_EN}{_DOB_YEAR_SEP}\d{{4}}"
    rf"|{_MONTH_EN}{_DOB_YEAR_SEP}\d{{1,2}}(?:st|nd|rd|th)?{_DOB_YEAR_SEP}\d{{4}}"
    rf"|{_MONTH_EN}{_DOB_YEAR_SEP}\d{{4}}"
    rf"|\d{{4}}{_DOB_SEP}{_MONTH_EN}{_DOB_YEAR_SEP}\d{{1,2}}"
    r"|\d{1,2}[ ]*[/.\-][ ]*\d{1,2}[ ]*[/.\-][ ]*\d{2,4}"
    r"|\d{4}[ ]*[/.\-][ ]*\d{1,2}[ ]*[/.\-][ ]*\d{1,2}"
    r"|\d{1,2}[ ]*[/.\-][ ]*\d{4}"
    r"|\d{1,2}[ ]*[/.\-][ ]*\d{1,2}"
    r"|(?:ngày[ ]*)?\d{1,2}[ ]*tháng[ ]*\d{1,2}(?:[ ]*(?:,[ ]*)?(?:năm[ ]*)?\d{4})?"
    r"|\d{1,2}[ ]*năm[ ]*\d{4}"
    r"|\d{4})(?!\d)"
)
_DOB_TRIGGER_RE: Final = re.compile(
    rf"(?<!\w)(?i:{_DOB_TRIGGERS})[ ]*(?:[:：][ ]*)?(?P<v>(?i:{_DOB_VALUE}))"
)
_DOB_STANDALONE_RE: Final = re.compile(
    r"(?<![\d/.\-])(?:(?P<d>\d{1,2})[/.\-](?P<m>\d{1,2})[/.\-](?P<y>\d{4})"
    r"|(?P<y2>\d{4})-(?P<m2>\d{1,2})-(?P<d2>\d{1,2}))(?![\d/\-]|\.\d)"
)
_DOB_MIN_YEAR: Final = 1950
_DOB_MIN_AGE: Final = 14

# --- AGE ---
_AGE_RES: Final = tuple(
    re.compile(pattern, re.IGNORECASE)
    for pattern in (
        r"(?<![\d.,])\d{1,2}[ ]*tuổi(?!\w)",
        r"(?<!\w)tuổi[ ]*(?:[:：][ ]*)?\d{1,2}(?!\w)",
        r"(?<!\w)age[ ]*[:：][ ]*\d{1,2}(?!\d)",
        r"(?<![\d.,])\d{1,2}[ ]*(?:years?|yrs?)[ ]*old(?!\w)",
        r"(?<![\d.,])\d{1,2}-year-old(?!\w)",
    )
)

# --- GENDER (span là phần giá trị) ---
_GENDER_RES: Final = tuple(
    re.compile(pattern)
    for pattern in (
        r"(?i:giới[ ]*tính)[ ]*(?:[:：][ ]*)?(?P<v>(?i:nam|nữ|khác))(?!\w)",
        r"(?<!\w)(?i:gender)[ ]*[:：][ ]*(?P<v>(?i:male|female|other|nam|nữ))(?!\w)",
        r"(?<!\w)(?i:tôi|em|mình)[ ]+là[ ]+(?P<v>(?i:nam|nữ|con[ ]+trai|con[ ]+gái))(?!\w)",
        r"(?<!\w)(?i:i[ ]+am|i['’]m)[ ]+a[ ]+(?P<v>(?i:male|female|man|woman))(?!\w)",
        r"(?<!\w)(?<!Việt )(?<!Viet )(?P<v>(?i:nam|nữ))(?=[ ]+sinh[ ]+viên)",
    )
)

# --- NAME ---
# Câu dẫn tên, không phân biệt hoa/thường. Ba nhóm quyết định phần tên theo sau được nhận ra sao:
# - person: câu dẫn rõ là tên người ("em tên là", "họ và tên:"): nhận cả tên viết thường;
# - bare: "tên là" trơn (có thể là tên biến/hàm): tên viết thường chỉ nhận khi bắt đầu bằng họ;
# - weak: "em là", "I'm"...: tên Title Case, còn VIẾT HOA/viết thường chỉ nhận khi bắt đầu bằng họ.
_NAME_TRIGGER_PERSON: Final = (
    r"(?:họ[ \t]+(?:và[ \t]+)?tên|full[ \t]+name)[ \t]*[:：][ \t]*(?:\n[ \t]*)?"
    r"|(?:tên[ \t]+(?:tôi|em|mình)[ \t]+là|(?:tôi|em|mình)[ \t]+tên(?:[ \t]+là)?"
    r"|my[ \t]+name(?:[ \t]+is|['’]s))[ \t]+"
)
_NAME_TRIGGER_BARE: Final = r"tên[ \t]+là[ \t]+"
# Nhãn đầu dòng ("Name:", "Tên:", "Full name:"): tên Title Case hoặc bắt đầu bằng họ Việt.
_NAME_TRIGGER_LABEL: Final = (
    r"(?m:^)[ \t]*(?:full[ \t]+name|name|họ[ \t]+(?:và[ \t]+)?tên|tên)[ \t]*[:：][ \t]*"
)
_NAME_TRIGGER_WEAK: Final = (
    r"(?:tôi|em|mình)[ \t]+là[ \t]+|i['’]m[ \t]+|i[ \t]+am[ \t]+|this[ \t]+is[ \t]+"
)
_NAME_TRIGGER_RES: Final = tuple(
    (lead, re.compile(rf"(?<!\w)(?i:{pattern})"))
    for lead, pattern in (
        ("any", _NAME_TRIGGER_PERSON),
        ("title_or_surname", _NAME_TRIGGER_BARE),
        ("title_or_surname", _NAME_TRIGGER_WEAK),
        ("title_or_surname", _NAME_TRIGGER_LABEL),
    )
)
_NAME_TITLE_RE: Final = re.compile(r"(?<!\w)(?:Mr|Mrs|Ms|Miss|MR|MRS|MISS)\.?[ \t]+")
_NAME_MAX_WORDS: Final = 4
_NAME_SYLLABLE_MAX_LEN: Final = 7
_NAME_GAP_RE: Final = re.compile(r"[ \t]+")
_NAME_NEWLINE_GAP_RE: Final = re.compile(r"[ \t]*\n[ \t]*")
_NAME_MAX_WORDS_AFTER_BREAK: Final = 2
_CV_HEAD_LINES: Final = 8
# Ký tự trang trí quanh tiêu đề mục ("## References", "• Skills", "§ SKILLS" do bộ đọc LaTeX sinh).
_CV_HEADING_TRIM: Final = " \t#*•·§-–—_=:：|"
# "References: Nguyễn Văn A, ..." viết cùng dòng với tiêu đề.
_CV_REFERENCE_INLINE_RE: Final = re.compile(
    rf"^[ \t#*•·§]*(?:{_alternation(CV_REFERENCE_HEADINGS_FOLDED)})"
    r"[ \t*]*[:：][ \t]*(?=\S)",
    re.IGNORECASE,
)
_CV_NAME_WORD_RE: Final = re.compile(rf"(?:{_TITLE}|[{_UP}]{{2,}})")
_SURNAMES_FOLDED: Final = VN_SURNAMES_UNAMBIGUOUS_FOLDED | VN_SURNAMES_NEED_MORE_FOLDED

# --- SCHOOL ---
_SCHOOL_VI_ALT: Final = "|".join(
    re.escape(keyword).replace(r"\ ", "[ ]+")
    for keyword in sorted(SCHOOL_KEYWORDS_VI, key=len, reverse=True)
)
_SCHOOL_VI_RE: Final = re.compile(rf"(?<!\w)(?i:(?:trường[ ]+)?(?:{_SCHOOL_VI_ALT}))(?!\w)")
# Tên chỉ nhận khi đứng ngay sau từ khóa trường ("đại học FPT"), không ẩn "FPT Software".
_SCHOOL_AFTER_KEYWORD_ONLY: Final = ("FPT",)
_SCHOOL_KNOWN_CI_RE: Final = re.compile(
    rf"[ ]+(?:{_alternation((*SCHOOL_NAMES, *SCHOOL_ACRONYMS, *_SCHOOL_AFTER_KEYWORD_ONLY))})"
    r"(?!\w)",
    re.IGNORECASE,
)
_SCHOOL_PROVINCE_TAIL_CI_RE: Final = re.compile(
    rf"[ ]+(?:{_alternation(VN_PROVINCES_AND_CITIES)})(?!\w)", re.IGNORECASE
)
_SCHOOL_TAIL_RE: Final = re.compile(r"[ ]+([^\s,.;:()\[\]]+)([,.;:()]?)")
_SCHOOL_MAX_TAIL_WORDS: Final = 6
_ORG_WORD: Final = rf"(?:{_TITLE}|[{_UP}]{{2,}})"
_SCHOOL_EN_OF_RE: Final = re.compile(
    rf"(?<!\w)University[ ]+of[ ]+{_TITLE_WORD}(?:[ ]+(?:(?:and|of)[ ]+)?{_TITLE_WORD}){{0,3}}"
)
_SCHOOL_EN_SUFFIX_RE: Final = re.compile(
    rf"(?<!\w)(?P<pre>(?:{_ORG_WORD}[ ]+){{1,3}})"
    r"(?:University|College|Institute[ ]+of[ ]+Technology|Academy)(?!\w)"
)
_ORG_WORD_RE: Final = re.compile(_ORG_WORD)
_SCHOOL_ACRONYM_RE: Final = re.compile(rf"(?<!\w)(?:{_alternation(SCHOOL_ACRONYMS)})(?!\w)")
_SCHOOL_NAME_RE: Final = re.compile(rf"(?<!\w)(?:{_alternation(SCHOOL_NAMES)})(?!\w)")

# --- LOCATION ---
_PROVINCE_RE: Final = re.compile(rf"(?<!\w)(?:{_alternation(VN_PROVINCES_AND_CITIES)})(?!\w)")
_ORIGIN_RE: Final = re.compile(
    r"(?<!\w)(?:(?i:quê)(?:[ ]+(?i:quán))?(?:[ ]+(?i:em|tôi|mình))?"
    r"(?:[ ]*[:：][ ]*|[ ]+(?i:ở|tại)[ ]+|[ ]+)"
    r"|(?i:sống)[ ]+(?i:ở|tại)[ ]+|(?i:hometown)[ ]*(?:[:：][ ]*)?)"
)
_PROVINCE_CI_RE: Final = re.compile(
    rf"(?:{_alternation(VN_PROVINCES_AND_CITIES)})(?!\w)", re.IGNORECASE
)
_PLACE_TOKEN_RE: Final = re.compile(r"([\w\-/]+)([,.;:()]?)")
_SPACES_RE: Final = re.compile(r"[ ]+")
_PLACE_MAX_TOKENS: Final = 8
_ADDRESS_KEY_RE: Final = re.compile(
    r"(?<!\w)(?:(?i:địa[ ]*chỉ)(?P<sep>[ ]*[:：][ ]*|[ ]+)|(?i:address)[ ]*[:：][ ]*)"
)
_ADDRESS_END_RE: Final = re.compile(r"[.;](?=\s|$)|\n")
_ADDRESS_START_RE: Final = re.compile(rf"(?:số(?!\w)|\d|[{_UP}][{_LO}])")
_STREET_WORDS_RE: Final = "|".join(STREET_WORDS)
_STREET_RE: Final = re.compile(
    rf"(?<![\w/])(?:(?i:số)[ ]*)?\d+[A-Za-z]?(?:/\d+[A-Za-z]?)*[ ]+(?i:{_STREET_WORDS_RE})(?!\w)"
    rf"(?:[ ]+(?:\d+[A-Za-z]?(?:/\d+[A-Za-z]?)*|(?i:{_STREET_WORDS_RE})(?!\w)))*"
    rf"(?:[ ]+{_TITLE_WORD}){{0,4}}"
)
_ADMIN_RE: Final = re.compile(
    r"(?<!\w)(?i:phường|quận|huyện|thị[ ]+xã|thị[ ]+trấn|thành[ ]+phố|xã|tỉnh)[ ]+"
    rf"(?:\d{{1,3}}(?!\w)|{_TITLE_WORD}(?:[ ]+{_TITLE_WORD}){{0,3}})"
)

_EXISTING_LABEL_RE: Final = re.compile(
    r"\[(?:EMAIL|PHONE|URL|NAME|SCHOOL|LOCATION|GENDER|AGE|DOB)\]"
)
_LABEL_ONLY_RE: Final = re.compile(r"\[[A-Z]+\]")


# --- Bộ dò (mỗi bộ trả danh sách PiiSpan, test được độc lập) ---
def find_emails(text: str) -> list[PiiSpan]:
    """Địa chỉ email, gồm local-part có `.`, `+`, `%`, `-`."""
    return [PiiSpan(m.start(), m.end(), "EMAIL") for m in _EMAIL_RE.finditer(text)]


def find_urls(text: str) -> list[PiiSpan]:
    """URL có scheme hoặc `www.`, và URL trần thuộc domain hồ sơ cá nhân."""
    spans: list[PiiSpan] = []
    for regex in (_URL_SCHEME_RE, _URL_BARE_RE):
        for m in regex.finditer(text):
            end = m.end()
            while end > m.start() and text[end - 1] in _URL_TRAILING:
                end -= 1
            if end > m.start():
                spans.append(PiiSpan(m.start(), end, "URL"))
    return spans


def find_phones(text: str) -> list[PiiSpan]:
    """Số điện thoại Việt Nam (di động và cố định, có/không mã nước)."""
    return [PiiSpan(m.start(), m.end(), "PHONE") for m in _PHONE_RE.finditer(text)]


def _valid_birth_date(day: int, month: int, year: int, max_year: int) -> bool:
    return 1 <= day <= 31 and 1 <= month <= 12 and _DOB_MIN_YEAR <= year <= max_year


def _years_plausible(value: str, max_year: int) -> bool:
    """Mọi số 4 chữ số trong giá trị ngày sinh đều nằm trong khoảng năm sinh hợp lệ."""
    return all(
        _DOB_MIN_YEAR <= int(year) <= max_year for year in re.findall(r"(?<!\d)\d{4}(?!\d)", value)
    )


def find_dobs(text: str) -> list[PiiSpan]:
    """Ngày sinh theo từ khóa, và ngày đầy đủ đứng riêng có năm hợp lý."""
    max_year = date.today().year - _DOB_MIN_AGE
    spans = [
        PiiSpan(*m.span("v"), "DOB")
        for m in _DOB_TRIGGER_RE.finditer(text)
        if _years_plausible(m.group("v"), max_year)
    ]
    for m in _DOB_STANDALONE_RE.finditer(text):
        if m.group("y"):
            day, month, year = int(m.group("d")), int(m.group("m")), int(m.group("y"))
        else:
            day, month, year = int(m.group("d2")), int(m.group("m2")), int(m.group("y2"))
        if _valid_birth_date(day, month, year, max_year):
            spans.append(PiiSpan(m.start(), m.end(), "DOB"))
    return spans


def find_ages(text: str) -> list[PiiSpan]:
    """Tuổi có từ khóa chỉ tuổi (`22 tuổi`, `Age: 21`, `22-year-old`)."""
    return [PiiSpan(m.start(), m.end(), "AGE") for regex in _AGE_RES for m in regex.finditer(text)]


def find_genders(text: str) -> list[PiiSpan]:
    """Giới tính theo ngữ cảnh (chỉ thay phần giá trị)."""
    return [PiiSpan(*m.span("v"), "GENDER") for regex in _GENDER_RES for m in regex.finditer(text)]


def _is_excluded_word(word: str) -> bool:
    """Từ không được coi là một phần tên người (từ dừng hoặc thuật ngữ kỹ thuật)."""
    return word.casefold() in NAME_STOPWORDS_FOLDED or is_tech_term(word)


def _word_shape(word: str) -> str | None:
    """Kiểu chữ của một từ: `title`, `caps` (>= 2 chữ), `lower`; None nếu lẫn lộn hoặc lạ."""
    if _TITLE_FULL_RE.fullmatch(word):
        return "title"
    if _CAPS_FULL_RE.fullmatch(word):
        return "caps"
    if _LOWER_FULL_RE.fullmatch(word):
        return "lower"
    return None


def _first_word_ok(shape: str, folded: str, lead: str) -> bool:
    """Từ đầu tiên của tên có được nhận theo chính sách `lead` không."""
    if lead == "any":
        return True
    if lead == "title_or_surname":
        return shape == "title" or folded in VN_SURNAMES_UNAMBIGUOUS_FOLDED
    return shape != "lower" and folded in _SURNAMES_FOLDED


def _next_word_ok(shape: str, lead_shape: str, word: str) -> bool:
    """Từ thứ hai trở đi: cùng kiểu chữ với từ đầu (từ đầu viết thường thì nhận mọi kiểu)."""
    if lead_shape == "lower":
        short = len(word) <= _NAME_SYLLABLE_MAX_LEN
        return short and word.casefold() not in NAME_BREAK_WORDS_FOLDED
    return shape == lead_shape and (lead_shape == "title" or len(word) <= _NAME_SYLLABLE_MAX_LEN)


def _read_name_words(
    text: str, pos: int, *, lead: str, free: bool = False
) -> list[tuple[int, int]]:
    """Đọc tối đa 4 từ tên liên tiếp từ `pos`; trả danh sách `(start, end)` các từ được nhận.

    Chỉ tab/dấu cách ngăn các âm tiết; tên bắt đầu bằng họ Việt cho phép thêm dấu xuống dòng
    sau từ thứ nhất và thứ hai (tên bị ngắt dòng, xem `_name_gap_end`).
    `free=True`: bộ dò họ không có câu dẫn, giới hạn độ dài âm tiết.
    """
    words: list[tuple[int, int]] = []
    lead_shape = ""
    first_is_surname = False
    cursor = pos
    for index in range(_NAME_MAX_WORDS):
        m = _WORD_RE.match(text, cursor)
        if m is None:
            break
        word, end = m.group(0), m.end()
        shape = _word_shape(word)
        folded = word.casefold()
        if shape is None or (end < len(text) and (text[end].isalnum() or text[end] == "_")):
            break
        if _is_excluded_word(word) or (shape == "lower" and folded in NAME_BREAK_WORDS_FOLDED):
            break
        if index == 0:
            if not _first_word_ok(shape, folded, lead):
                break
            lead_shape = shape
            first_is_surname = folded in _SURNAMES_FOLDED
        elif not _next_word_ok(shape, lead_shape, word) or (
            free and len(word) > _NAME_SYLLABLE_MAX_LEN
        ):
            break
        words.append((m.start(), end))
        next_pos = _name_gap_end(text, end, may_cross_newline=first_is_surname and index < 2)
        if next_pos is None:
            break
        cursor = next_pos
    return words


def _name_gap_end(text: str, end: int, *, may_cross_newline: bool) -> int | None:
    """Vị trí đầu từ kế tiếp sau khoảng ngăn (tab/dấu cách); None nếu không có khoảng ngăn.

    Khi `may_cross_newline`, cho phép một dấu xuống dòng nếu dòng kế tiếp ngắn (tối đa 2 từ) và
    không có dấu `:` (tránh nuốt dòng nhãn như `Ngày sinh: ...`).
    """
    gap = _NAME_GAP_RE.match(text, end)
    if gap is not None:
        return gap.end()
    if not may_cross_newline:
        return None
    crossed = _NAME_NEWLINE_GAP_RE.match(text, end)
    if crossed is None:
        return None
    line_end = text.find("\n", crossed.end())
    rest = text[crossed.end() : line_end if line_end >= 0 else len(text)]
    if ":" in rest or len(rest.split()) > _NAME_MAX_WORDS_AFTER_BREAK:
        return None
    return crossed.end()


def _starts_with_not_name_phrase(words: Sequence[str]) -> bool:
    """2-3 từ đầu là cụm thông dụng bắt đầu bằng một họ (`ĐÀO TẠO`, `ĐOÀN THANH NIÊN`)."""
    for size in (2, 3):
        if len(words) >= size and " ".join(words[:size]).casefold() in NOT_NAME_PHRASES_FOLDED:
            return True
    return False


def _is_not_name_phrase(text: str, words: Sequence[tuple[int, int]]) -> bool:
    """Các từ đầu của span là cụm thông dụng bắt đầu bằng một họ (xem trên)."""
    return _starts_with_not_name_phrase([text[start:end] for start, end in words])


def _surname_spans(text: str) -> list[PiiSpan]:
    """Họ Việt (Title Case hoặc VIẾT HOA) + 1-3 âm tiết; họ dễ trùng nghĩa cần >= 2 âm tiết."""
    spans: list[PiiSpan] = []
    for m in _WORD_RE.finditer(text):
        if m.start() > 0 and (text[m.start() - 1].isalnum() or text[m.start() - 1] == "_"):
            continue
        folded = m.group(0).casefold()
        if folded in VN_SURNAMES_UNAMBIGUOUS_FOLDED:
            min_following = 1
        elif folded in VN_SURNAMES_NEED_MORE_FOLDED:
            min_following = 2
        else:
            continue
        words = _read_name_words(text, m.start(), lead="surname", free=True)
        if len(words) - 1 >= min_following and not _is_not_name_phrase(text, words):
            spans.append(PiiSpan(words[0][0], words[-1][1], "NAME"))
    return spans


def _trigger_spans(text: str) -> list[PiiSpan]:
    spans: list[PiiSpan] = []
    for lead, regex in _NAME_TRIGGER_RES:
        for m in regex.finditer(text):
            words = _read_name_words(text, m.end(), lead=lead)
            if words:
                spans.append(PiiSpan(words[0][0], words[-1][1], "NAME"))
    for m in _NAME_TITLE_RE.finditer(text):
        words = _read_name_words(text, m.end(), lead="title_or_surname")
        if words:
            spans.append(PiiSpan(m.start(), words[-1][1], "NAME"))
    return spans


def _is_caps_name_line(words: Sequence[str]) -> bool:
    """Dòng toàn chữ HOA 2-5 từ bắt đầu bằng họ Việt (họ dễ trùng nghĩa cần >= 3 từ)."""
    if not 2 <= len(words) <= 5 or not all(_CAPS_FULL_RE.fullmatch(w) for w in words):
        return False
    first = words[0].casefold()
    unambiguous = first in VN_SURNAMES_UNAMBIGUOUS_FOLDED
    if not unambiguous and not (first in VN_SURNAMES_NEED_MORE_FOLDED and len(words) >= 3):
        return False
    if any(_is_excluded_word(w) for w in words):
        return False
    return not _starts_with_not_name_phrase(words)


def _cv_name_line_spans(text: str) -> list[PiiSpan]:
    """Dòng họ tên ở đầu CV.

    Dòng không rỗng đầu tiên (bỏ qua dòng tiêu đề như `CURRICULUM VITAE`) nếu trông như họ tên
    (2-5 từ viết hoa); và trong 8 dòng đầu, mọi dòng toàn chữ HOA bắt đầu bằng họ Việt.
    """
    spans: list[PiiSpan] = []
    offset = 0
    seen = 0
    first_name_line_done = False
    for line in text.split("\n"):
        stripped = line.strip()
        start = offset + (line.index(stripped) if stripped else 0)
        offset += len(line) + 1
        if not stripped:
            continue
        seen += 1
        if seen > _CV_HEAD_LINES:
            break
        if stripped.casefold().rstrip(":") in CV_TITLE_LINES_FOLDED:
            continue
        words = re.split(r"[ \t]+", stripped)
        plausible = (
            not first_name_line_done
            and 2 <= len(words) <= 5
            and all(_CV_NAME_WORD_RE.fullmatch(w) for w in words)
            and not any(_is_excluded_word(w) for w in words)
            and not _starts_with_not_name_phrase(words)
        )
        first_name_line_done = True
        if len(stripped) <= 60 and (plausible or _is_caps_name_line(words)):
            spans.append(PiiSpan(start, start + len(stripped), "NAME"))
    return spans


# Từ khóa (đã casefold) cho thấy một dòng ngắn là tiêu đề mục CV ("Technical Projects", "Dự án nổi
# bật"): dùng để kết thúc mục người tham chiếu kể cả khi tiêu đề không có trong lexicon.
_CV_HEADING_HINTS: Final[tuple[str, ...]] = (
    "project", "dự án", "skill", "kỹ năng", "kĩ năng", "experience", "kinh nghiệm", "education",
    "học vấn", "certif", "chứng chỉ", "award", "giải thưởng", "activit", "hoạt động", "language",
    "ngoại ngữ", "publication", "interest", "sở thích", "summary", "objective", "mục tiêu",
)  # fmt: skip
_CV_HEADING_MAX_WORDS: Final = 6
_CV_HEADING_MAX_CHARS: Final = 50


def _looks_like_cv_heading(stripped: str, key: str) -> bool:
    """Dòng có dáng tiêu đề mục: `§`/`#` đầu dòng, có trong lexicon, hoặc ngắn và có từ khóa mục."""
    if stripped.startswith(("§", "#")):
        return True
    if key in CV_SECTION_HEADINGS_FOLDED or key in CV_TITLE_LINES_FOLDED:
        return True
    if len(key) > _CV_HEADING_MAX_CHARS or len(key.split()) > _CV_HEADING_MAX_WORDS:
        return False
    if stripped.rstrip().endswith((".", ",", ";")):
        return False
    return any(hint in key for hint in _CV_HEADING_HINTS)


def _cv_heading_key(line: str) -> str:
    """Khóa so khớp tiêu đề mục: bỏ ký tự trang trí hai đầu, casefold."""
    return line.strip().strip(_CV_HEADING_TRIM).casefold()


def _cv_reference_section_spans(text: str) -> list[PiiSpan]:
    """Mục người tham chiếu/giới thiệu của CV: che mọi dòng của mục tới tiêu đề mục kế tiếp.

    Tên người tham chiếu thường đứng trơn ("Michael Anderson, giảng viên hướng dẫn") nên bộ dò
    tên theo cụm dẫn hoặc họ Việt không bắt được. Mục này không chứa thông tin hệ thống cần (chỉ
    lấy dự án và kỹ năng), nên che cả dòng là an toàn. Gặp dòng có dáng tiêu đề mục thì dừng, để
    không che nhầm phần dự án nằm sau mục này.
    """
    spans: list[PiiSpan] = []
    offset = 0
    inside = False
    for line in text.split("\n"):
        stripped = line.strip()
        start = offset + (line.index(stripped) if stripped else 0)
        offset += len(line) + 1
        if not stripped:
            continue
        key = _cv_heading_key(stripped)
        if key in CV_REFERENCE_HEADINGS_FOLDED:
            inside = True
            continue
        inline = _CV_REFERENCE_INLINE_RE.match(stripped)
        if inline is not None:
            inside = True
            spans.append(PiiSpan(start + inline.end(), start + len(stripped), "NAME"))
            continue
        if inside and _looks_like_cv_heading(stripped, key):
            inside = False
            continue
        if inside:
            spans.append(PiiSpan(start, start + len(stripped), "NAME"))
    return spans


def find_names(text: str, source: RedactionSource = "free_text") -> list[PiiSpan]:
    """Tên người: sau cụm dẫn, sau danh xưng, họ Việt + âm tiết, dòng họ tên đầu CV."""
    spans = _trigger_spans(text)
    spans += _surname_spans(text)
    if source == "cv":
        spans += _cv_name_line_spans(text)
        spans += _cv_reference_section_spans(text)
    return spans


def _school_tail_end(text: str, pos: int) -> int | None:
    """Vị trí cuối của phần tên trường theo sau từ khóa tiếng Việt; None nếu không có."""
    end: int | None = None
    for count in range(_SCHOOL_MAX_TAIL_WORDS):
        m = _SCHOOL_TAIL_RE.match(text, pos)
        if m is None:
            break
        word, punct = m.group(1), m.group(2)
        if word.casefold() in SCHOOL_STOPWORDS_VI:
            break
        if count == 0 and not (word[0].isupper() or word[0].isdigit()):
            break
        end = m.end(1)
        pos = end
        if punct:
            break
    return end


def _school_known_lower_tail_end(text: str, pos: int) -> int | None:
    """Tên trường viết thường sau từ khóa ("đại học bách khoa hà nội"): chỉ nhận tên đã biết.

    Khớp không phân biệt hoa/thường với `SCHOOL_NAMES`/`SCHOOL_ACRONYMS`, rồi nuốt thêm tên
    tỉnh/thành đứng liền sau nếu có.
    """
    known = _SCHOOL_KNOWN_CI_RE.match(text, pos)
    if known is None:
        return None
    end = known.end()
    province = _SCHOOL_PROVINCE_TAIL_CI_RE.match(text, end)
    return province.end() if province else end


def find_schools(text: str) -> list[PiiSpan]:
    """Tên trường: từ khóa VI + tên, `University of ...`, `<Tên> University`, viết tắt."""
    spans: list[PiiSpan] = []
    for m in _SCHOOL_VI_RE.finditer(text):
        # Từ khóa viết thường không có "trường" ("kiến thức đại học Machine Learning") dễ mang
        # nghĩa trình độ: chỉ nhận khi theo sau là tên trường đã biết.
        keyword = m.group(0)
        trusted = keyword[0].isupper() or keyword.casefold().startswith("trường")
        end = _school_tail_end(text, m.end()) if trusted else None
        if end is None:
            end = _school_known_lower_tail_end(text, m.end())
        if end is not None:
            spans.append(PiiSpan(m.start(), end, "SCHOOL"))
    for m in _SCHOOL_EN_OF_RE.finditer(text):
        spans.append(PiiSpan(m.start(), m.end(), "SCHOOL"))
    for m in _SCHOOL_EN_SUFFIX_RE.finditer(text):
        pre = m.group("pre")
        first = next(
            (w for w in _ORG_WORD_RE.finditer(pre) if not _is_excluded_word(w.group(0))), None
        )
        if first is not None:
            spans.append(PiiSpan(m.start("pre") + first.start(), m.end(), "SCHOOL"))
    for regex in (_SCHOOL_ACRONYM_RE, _SCHOOL_NAME_RE):
        spans += [PiiSpan(m.start(), m.end(), "SCHOOL") for m in regex.finditer(text)]
    return spans


def _place_end(text: str, pos: int) -> int | None:
    """Vị trí cuối của cụm địa danh (các từ viết hoa/từ hành chính) bắt đầu ở `pos`."""
    end: int | None = None
    pos_now = pos
    for _ in range(_PLACE_MAX_TOKENS):
        m = _PLACE_TOKEN_RE.match(text, pos_now)
        if m is None:
            break
        token = m.group(1)
        if not (token[0].isupper() or token[0].isdigit() or token.casefold() in ADMIN_WORDS):
            break
        end = m.end(1)
        if m.group(2):
            break
        gap = _SPACES_RE.match(text, end)
        if gap is None:
            break
        pos_now = gap.end()
    return end


def _origin_spans(text: str) -> list[PiiSpan]:
    spans: list[PiiSpan] = []
    for m in _ORIGIN_RE.finditer(text):
        first = _PLACE_TOKEN_RE.match(text, m.end())
        if first is None:
            continue
        if first.group(1)[0].isupper() or first.group(1)[0].isdigit():
            end = _place_end(text, m.end())
        else:
            # Viết thường ("quê em ở nghệ an"): chỉ nhận khi khớp tên tỉnh/thành đã biết.
            known = _PROVINCE_CI_RE.match(text, m.end())
            end = known.end() if known else None
        if end is not None:
            spans.append(PiiSpan(m.end(), end, "LOCATION"))
    return spans


def _address_spans(text: str) -> list[PiiSpan]:
    spans: list[PiiSpan] = []
    for m in _ADDRESS_KEY_RE.finditer(text):
        start = m.end()
        stop = _ADDRESS_END_RE.search(text, start)
        end = stop.start() if stop else len(text)
        value = text[start:end].rstrip()
        if not value or value.startswith("["):
            continue
        has_colon = m.group("sep") is None or ":" in m.group(0) or "：" in m.group(0)
        if not has_colon and not _ADDRESS_START_RE.match(value):
            continue
        spans.append(PiiSpan(start, start + len(value), "LOCATION"))
    return spans


def _street_spans(text: str) -> list[PiiSpan]:
    spans: list[PiiSpan] = []
    for m in _STREET_RE.finditer(text):
        matched = m.group(0)
        has_house_no = matched.casefold().startswith("số")
        body = matched[2:] if has_house_no else matched
        has_name = any(w.group(0)[0].isupper() for w in re.finditer(r"[^\W\d_]+", body))
        if has_house_no or has_name:
            spans.append(PiiSpan(m.start(), m.end(), "LOCATION"))
    return spans


def find_locations(text: str) -> list[PiiSpan]:
    """Tỉnh/thành, quê quán, nơi sống, địa chỉ, đường phố và đơn vị hành chính."""
    spans = [PiiSpan(m.start(), m.end(), "LOCATION") for m in _PROVINCE_RE.finditer(text)]
    spans += _origin_spans(text)
    spans += _address_spans(text)
    spans += _street_spans(text)
    spans += [PiiSpan(m.start(), m.end(), "LOCATION") for m in _ADMIN_RE.finditer(text)]
    return spans


# --- Gộp span và thay thế ---
def _merge_spans(spans: Sequence[PiiSpan]) -> list[PiiSpan]:
    """Gộp span chồng nhau thành span hợp; nhãn theo ưu tiên, cùng ưu tiên lấy span dài hơn."""
    merged: list[PiiSpan] = []
    group: list[PiiSpan] = []
    group_end = -1

    def flush() -> None:
        if group:
            best = min(group, key=lambda s: (_PRIORITY[s.label], -(s.end - s.start)))
            merged.append(PiiSpan(min(s.start for s in group), group_end, best.label))

    for span in sorted(spans, key=lambda s: (s.start, s.end)):
        if group and span.start < group_end:
            group.append(span)
            group_end = max(group_end, span.end)
        else:
            flush()
            group = [span]
            group_end = span.end
    flush()
    return merged


@lru_cache(maxsize=32)
def _protected_pattern(extra_terms: frozenset[str]) -> re.Pattern[str]:
    return build_terms_pattern(set(TECH_TERMS) | set(extra_terms))


def _remap_spans(spans: Sequence[PiiSpan], mapping: Sequence[int]) -> list[PiiSpan]:
    """Đưa span trên bản phụ (ký tự vô hình thành dấu cách) về offset của bản chính."""
    remapped = [PiiSpan(mapping[s.start], mapping[s.end], s.label) for s in spans]
    return [s for s in remapped if s.start < s.end]


def _covered(span: PiiSpan, intervals: Sequence[tuple[int, int]]) -> bool:
    return any(start <= span.start and span.end <= end for start, end in intervals)


def _merge_intervals(raw: list[tuple[int, int]]) -> list[tuple[int, int]]:
    result: list[tuple[int, int]] = []
    for start, end in sorted(raw):
        if result and start <= result[-1][1]:
            result[-1] = (result[-1][0], max(result[-1][1], end))
        else:
            result.append((start, end))
    return result


class PiiRedactor:
    """Bộ ẩn PII dùng chung; tạo một lần rồi gọi `redact` nhiều lần."""

    def __init__(
        self,
        *,
        protected_terms: Iterable[str] = (),
        name_detectors: Sequence[NameDetector] = (),
    ) -> None:
        extra = frozenset(term.strip() for term in protected_terms if term.strip())
        self._protected = _protected_pattern(extra)
        self._name_detectors = tuple(name_detectors)

    def _collect(self, text: str, source: RedactionSource) -> list[PiiSpan]:
        regex_spans = [
            *find_emails(text),
            *find_urls(text),
            *find_phones(text),
            *find_dobs(text),
            *find_ages(text),
            *find_genders(text),
        ]
        heuristic = [
            *find_schools(text),
            *find_locations(text),
            *find_names(text, source),
        ]
        for detector in self._name_detectors:
            heuristic += [
                span for span in detector.find(text) if 0 <= span.start < span.end <= len(text)
            ]
        if heuristic:
            intervals = _merge_intervals(
                [(m.start(), m.end()) for m in self._protected.finditer(text)]
            )
            heuristic = [s for s in heuristic if not _covered(s, intervals)]
        return [*regex_spans, *heuristic]

    def redact(self, text: str, *, source: RedactionSource = "free_text") -> RedactionResult:
        """Ẩn PII trong `text` (đã được chuẩn hóa trước); trả văn bản mới và số lần ẩn."""
        variants = normalize_text_variants(text)
        normalized = variants.text
        if not normalized:
            return RedactionResult("", {})
        labels = [m.span() for m in _EXISTING_LABEL_RE.finditer(normalized)]
        found = self._collect(normalized, source)
        if variants.mapping is not None:
            found += _remap_spans(self._collect(variants.spaced, source), variants.mapping)
        spans = [
            span
            for span in found
            if not any(span.start < end and start < span.end for start, end in labels)
        ]
        merged = _merge_spans(spans)
        pieces: list[str] = []
        cursor = 0
        for span in merged:
            pieces.append(normalized[cursor : span.start])
            pieces.append(f"[{span.label}]")
            cursor = span.end
        pieces.append(normalized[cursor:])
        counts: Counter[PiiLabel] = Counter(span.label for span in merged)
        return RedactionResult("".join(pieces), dict(counts))


@lru_cache(maxsize=1)
def get_default_redactor() -> PiiRedactor:
    """Bộ ẩn PII mặc định (regex biên dịch một lần ở mức module)."""
    return PiiRedactor()


def redact_text(text: str, *, source: RedactionSource = "free_text") -> str:
    """Tiện ích: ẩn PII bằng bộ mặc định và chỉ trả văn bản."""
    return get_default_redactor().redact(text, source=source).text


def has_only_labels(text: str) -> bool:
    """`text` có còn nội dung ngoài nhãn `[XXX]` và dấu câu/khoảng trắng không."""
    stripped = _LABEL_ONLY_RE.sub("", text)
    return not any(char.isalnum() for char in stripped)
