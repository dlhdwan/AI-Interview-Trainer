"""Tiện ích bọc dữ liệu không tin cậy (JD, câu trả lời ứng viên...) trước khi đưa vào prompt.

Module trung lập: chỉ import thư viện chuẩn, dùng chung cho Agent 1 và Agent 2.
"""

import re


def wrap_untrusted(tag: str, text: str) -> str:
    r"""Bọc `text` trong thẻ `<tag>`, vô hiệu hóa mọi mở đầu thẻ trùng tên nằm trong `text`.

    Mọi dấu `<` đứng trước (tùy khoảng trắng, tùy dấu `/`) tên thẻ ở ranh giới từ, không phân biệt
    hoa thường, bị thoát thành `<\` (thêm một dấu gạch ngược sau `<`), bất kể phần phía sau ra sao
    (thiếu `>`, có thuộc tính, có `/>`...). Ví dụ `</tag>` thành `<\/tag>`, `<tag x="1">` thành
    `<\tag x="1">`. Nhờ vậy văn bản bên trong không còn chuỗi con thô `<tag` hay `</tag` nào và
    không thể đóng hay mở lại thẻ.
    """
    pattern = re.compile(rf"<(?=\s*/?\s*{re.escape(tag)}\b)", re.IGNORECASE)
    safe = pattern.sub("<\\\\", text)
    return f"<{tag}>\n{safe}\n</{tag}>"
