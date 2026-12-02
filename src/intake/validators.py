"""Chuẩn hóa và kiểm tra dữ liệu nhập từ ứng viên (độ dài, định dạng, danh sách skills).

Thông điệp lỗi chỉ nêu tên ô và giới hạn, không bao giờ trích nội dung đầu vào.
"""

import re
import unicodedata
from dataclasses import dataclass
from typing import Final, Literal

from src.core.errors import InputValidationError

TextField = Literal["jd", "project_pitch", "skills", "answer"]

_FIELD_LABELS: Final[dict[str, str]] = {
    "jd": "JD",
    "project_pitch": "Project Pitch",
    "skills": "Skills",
    "answer": "Câu trả lời",
}

# Ký tự vô hình hay dùng để lách bộ ẩn PII: zero-width, BOM, soft hyphen, ký tự điều hướng,
# combining grapheme joiner, Mongolian vowel separator, invisible operators và các ký tự
# "filler" của Hangul (NFKC đưa U+3164, U+FFA0 về U+1160).
_INVISIBLE_CHARS: Final[frozenset[str]] = frozenset("​‌‍⁠﻿­‎‏‪‫‬‭‮⁦⁧⁨⁩͏᠎⁡⁢⁣⁤ᅟᅠㅤﾠ")
# Ngoài danh sách trên, mọi ký tự thuộc nhóm Unicode `Cf` đều bị coi là vô hình, cộng thêm
# các ký tự không thuộc Cf nhưng cũng không hiển thị: Braille trống (U+2800), nguyên âm ẩn
# Khmer (U+17B4-17B5), dấu Mongolian (U+1806, U+180B-180F) và các variation selector.
_INVISIBLE_RANGES: Final = (
    (0x2800, 0x2800),
    (0x17B4, 0x17B5),
    (0x1806, 0x1806),
    (0x180B, 0x180F),
    (0xFE00, 0xFE0F),
    (0xE0100, 0xE01EF),
)
# Các loại dấu gạch Unicode (U+2010-2015, U+2212) đưa về `-` để regex số điện thoại/ngày dò được.
_DASH_CHARS: Final[frozenset[str]] = frozenset("‐‑‒–—―−")
_SKILL_SEPARATORS_RE: Final = re.compile(r"[,;\n•|]")
_PDF_MAGIC: Final = b"%PDF-"


@dataclass(frozen=True)
class NormalizedText:
    """Văn bản đã chuẩn hóa, kèm bản phụ cho ký tự vô hình nằm giữa hai chữ cái.

    - `text`: bản chính, ký tự vô hình bị xóa (`Nguyễn<ZWSP>Văn` thành `NguyễnVăn`).
    - `spaced`: bản phụ, ký tự vô hình giữa hai chữ cái thành dấu cách (`Nguyễn Văn`).
      Bộ ẩn PII dò trên cả hai để không bị lách bằng cách xóa hoặc chèn ký tự vô hình.
    - `mapping`: offset trong `spaced` (độ dài `len(spaced) + 1`) về offset trong `text`;
      None khi không có ký tự vô hình giữa hai chữ cái (hai bản trùng nhau).
    """

    text: str
    spaced: str
    mapping: tuple[int, ...] | None


def _map_char(char: str) -> str | None:
    """Đổi một ký tự về dạng chuẩn; None nếu phải bỏ (điều khiển, surrogate)."""
    if char in _DASH_CHARS:
        return "-"
    category = unicodedata.category(char)
    if category == "Zs":
        return " "
    if category in {"Zl", "Zp"}:
        return "\n"
    if category in {"Cc", "Cs"} and char not in "\n\t":
        return None
    return char


def _is_invisible(char: str) -> bool:
    """Ký tự vô hình: danh sách cố định, nhóm Unicode `Cf`, và các khoảng không hiển thị."""
    if char in _INVISIBLE_CHARS:
        return True
    code = ord(char)
    if any(low <= code <= high for low, high in _INVISIBLE_RANGES):
        return True
    return unicodedata.category(char) == "Cf"


def _is_letter(char: str) -> bool:
    return unicodedata.category(char).startswith("L")


def _split_segments(text: str) -> list[str]:
    """Tách văn bản tại mỗi chỗ ký tự vô hình/điều khiển nằm giữa hai chữ cái."""
    segments: list[list[str]] = [[]]
    gap = False
    for char in text:
        mapped = None if _is_invisible(char) else _map_char(char)
        if mapped is None:
            gap = True
            continue
        current = segments[-1]
        if gap and current and _is_letter(current[-1]) and _is_letter(mapped):
            segments.append([])
            current = segments[-1]
        gap = False
        current.append(mapped)
    joined = ["".join(seg) for seg in segments]
    joined[0] = joined[0].lstrip()
    joined[-1] = joined[-1].rstrip()
    return joined


def normalize_text_variants(text: str) -> NormalizedText:
    """Chuẩn hóa văn bản và dựng bản phụ để dò PII chống lách bằng ký tự vô hình.

    Các bước: NFKC (chữ số/`@`/chữ cái fullwidth về ASCII), xuống dòng `\\n`, bỏ ký tự vô hình
    và điều khiển, loại khoảng trắng Unicode về dấu cách, dấu gạch Unicode về `-`, NFC, strip.
    Giữ `\\n` và `\\t`.
    """
    unified = text.replace("\r\n", "\n").replace("\r", "\n")
    prepared = unicodedata.normalize("NFKC", unified)
    segments = [unicodedata.normalize("NFC", seg) for seg in _split_segments(prepared)]
    main = "".join(segments)
    if len(segments) == 1:
        return NormalizedText(main, main, None)
    mapping: list[int] = []
    offset = 0
    for index, seg in enumerate(segments):
        mapping.extend(range(offset, offset + len(seg)))
        offset += len(seg)
        if index < len(segments) - 1:
            mapping.append(offset)
    mapping.append(offset)
    return NormalizedText(main, " ".join(segments), tuple(mapping))


def normalize_text(text: str) -> str:
    """Chuẩn hóa văn bản (bản chính của `normalize_text_variants`)."""
    return normalize_text_variants(text).text


def check_text_field(
    field: TextField,
    text: str | None,
    *,
    min_chars: int,
    max_chars: int,
) -> str:
    """Chuẩn hóa rồi kiểm độ dài một ô văn bản; trả về văn bản đã chuẩn hóa."""
    label = _FIELD_LABELS[field]
    normalized = normalize_text(text) if text else ""
    if min_chars > 0 and not normalized:
        raise InputValidationError(f"{label} không được để trống.", code=f"{field}_empty")
    if len(normalized) < min_chars:
        raise InputValidationError(
            f"{label} quá ngắn: cần ít nhất {min_chars} ký tự.", code=f"{field}_too_short"
        )
    if len(normalized) > max_chars:
        raise InputValidationError(
            f"{label} quá dài: tối đa {max_chars} ký tự.", code=f"{field}_too_long"
        )
    return normalized


def parse_skills(
    text: str | None,
    *,
    max_items: int = 30,
    max_item_chars: int = 60,
    max_total_chars: int,
) -> list[str]:
    """Tách ô Skills thành danh sách, khử trùng không phân biệt hoa thường, giữ thứ tự."""
    if not text:
        return []
    raw_items = [item.strip() for item in _SKILL_SEPARATORS_RE.split(normalize_text(text))]
    items = [item for item in raw_items if item]

    result: list[str] = []
    seen: set[str] = set()
    for position, item in enumerate(items, start=1):
        if len(item) > max_item_chars:
            raise InputValidationError(
                f"Skills: mục {position} dài quá {max_item_chars} ký tự.", code="skills_item_long"
            )
        key = item.casefold()
        if key not in seen:
            seen.add(key)
            result.append(item)

    if len(result) > max_items:
        raise InputValidationError(f"Skills: tối đa {max_items} mục.", code="skills_too_many")
    if len(", ".join(result)) > max_total_chars:
        raise InputValidationError(
            f"Skills: tổng độ dài tối đa {max_total_chars} ký tự.", code="skills_too_long"
        )
    return result


def check_cv_upload(data: bytes, *, max_bytes: int) -> None:
    """Chặn file CV rỗng, quá dung lượng hoặc không phải PDF (kiểm header `%PDF-`)."""
    if not data:
        raise InputValidationError("File CV rỗng.", code="cv_invalid")
    if len(data) > max_bytes:
        raise InputValidationError(f"File CV quá lớn: tối đa {max_bytes} byte.", code="cv_invalid")
    if not data.startswith(_PDF_MAGIC):
        raise InputValidationError("File CV phải là PDF.", code="cv_invalid")


def check_answer(text: str, *, max_chars: int) -> str:
    """Chuẩn hóa câu trả lời, không cho rỗng và không vượt `max_chars`."""
    return check_text_field("answer", text, min_chars=1, max_chars=max_chars)
