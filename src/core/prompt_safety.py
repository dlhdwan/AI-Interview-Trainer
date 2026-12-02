"""Tiện ích bọc dữ liệu không tin cậy (JD, câu trả lời ứng viên...) trước khi đưa vào prompt.

Module trung lập: chỉ import thư viện chuẩn, dùng chung cho Agent 1 và Agent 2.
"""

import re
import unicodedata

_KEEP_CONTROL = frozenset("\n\r\t")
# Biến thể của `<` (fullwidth U+FF1C, small form U+FE64) chuẩn hóa về `<` để bị thoát như `<`.
_LT_VARIANTS = str.maketrans({"＜": "<", "﹤": "<"})


def _normalize(text: str) -> str:
    """Bỏ ký tự vô hình (Cf) và điều khiển (Cc, trừ xuống dòng/tab), chuẩn hóa biến thể của `<`."""
    kept = (
        ch
        for ch in text
        if unicodedata.category(ch) != "Cf"
        and (unicodedata.category(ch) != "Cc" or ch in _KEEP_CONTROL)
    )
    return "".join(kept).translate(_LT_VARIANTS)


def _build_tag_pattern(tag: str) -> re.Pattern[str]:
    """Regex khớp dấu `<` mở đầu một thẻ cần vô hiệu hóa (phần sau `<` chỉ là lookahead)."""
    own_tag = rf"\s*/*\s*{re.escape(tag)}\b"  # A: thẻ bao, mở hoặc đóng, có thể cách khoảng trắng
    any_open = r"[^\W\d]"  # B: thẻ mở bất kỳ, chữ cái (kể cả có dấu) hoặc `_` ngay sau `<`
    any_close = r"\s*/+\s*[^\W\d]"  # C: thẻ đóng bất kỳ (chấp nhận nhiều dấu `/`)
    control = r"\|.*?\|>"  # D: token điều khiển dạng `<|im_start|>`
    return re.compile(rf"<(?={own_tag}|{any_open}|{any_close}|{control})", re.IGNORECASE)


def wrap_untrusted(tag: str, text: str) -> str:
    r"""Bọc `text` trong thẻ `<tag>`, vô hiệu hóa mọi thẻ XML nằm trong `text`.

    Một dấu `<` bị thoát thành `<\` (thêm một dấu gạch ngược sau `<`) khi sau nó là:
    - tên thẻ bao `tag` ở ranh giới từ (tùy khoảng trắng, tùy các `/`), không phân biệt hoa thường;
    - một chữ cái hoặc `_` đứng liền sau `<` (thẻ mở bất kỳ như `<system>`);
    - tùy khoảng trắng, một hay nhiều `/`, tùy khoảng trắng, rồi một chữ cái hoặc `_` (thẻ đóng);
    - token điều khiển dạng `<|...|>` (ví dụ `<|im_start|>`).
    Trước khi khớp, ký tự vô hình (loại Cf) và ký tự điều khiển (Cc, trừ `\n`, `\r`, `\t`) bị bỏ,
    còn `＜` (U+FF1C) và `﹤` (U+FE64) được chuẩn hóa thành `<`.
    Ví dụ `</tag>` thành `<\/tag>`, `<b>hi</b>` thành `<\b>hi<\/b>`. Nhờ vậy văn bản bên trong
    không thể đóng hay mở thẻ nào, kể cả thẻ của prompt. Văn bản thường như `a < b`, `x<5`, `<=`,
    `<-` giữ nguyên. Thẻ mở có khoảng trắng sau `<` (`< system>`) không bị thoát để giữ `a < b`.
    """
    safe = _build_tag_pattern(tag).sub("<\\\\", _normalize(text))
    return f"<{tag}>\n{safe}\n</{tag}>"
