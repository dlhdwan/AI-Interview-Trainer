"""Bộ tách từ cho BM25: tách âm tiết/từ theo regex rồi thêm bigram liền kề trong cùng cụm.

Phải chạy giống hệt lúc dựng index (offline) và lúc truy vấn; mọi thay đổi hành vi phải
tăng `TOKENIZER_ID` để index cũ bị phát hiện là không tương thích.
"""

import re
import unicodedata
from typing import Final

TOKENIZER_ID: Final = "vi_syllable_bigram_v2"
# Chữ cái đơn có nghĩa kỹ thuật (sau casefold): ngôn ngữ C/R, k trong kNN/top k, Q/K/V attention.
SINGLE_CHAR_KEEP: Final[frozenset[str]] = frozenset({"c", "r", "k", "q", "v"})

# [?: a / b] giữ cả hai cách đọc; [?] bị bỏ
_ALT_READING_RE: Final = re.compile(r"\[\?:([^\]]*)\]")
_UNREADABLE_RE: Final = re.compile(r"\[\?\]")
# Ký hiệu markdown ở đầu dòng: heading, trích dẫn, gạch đầu dòng
_LINE_PREFIX_RE: Final = re.compile(r"^[ \t]*(?:#+|>+|-(?=\s))[ \t]*", re.MULTILINE)
_MARKDOWN_NOISE_RE: Final = re.compile(r"\*\*|`|\|")
# Ngắt cụm: xuống dòng, dấu câu; dấu chấm chỉ ngắt khi đứng cuối từ (giữ được node.js)
_PHRASE_SPLIT_RE: Final = re.compile(r"[\n,;:!?()\[\]{}\"'“”‘’]+|\.+(?=\s|$)")
_TOKEN_RE: Final = re.compile(r"[\w][\w+#.\-]*[\w+#]|\w")


def _normalize(text: str) -> str:
    """NFC, casefold và làm sạch ký hiệu markdown/ô OCR không đọc được."""
    text = unicodedata.normalize("NFC", text).casefold()
    text = unicodedata.normalize("NFC", text)
    text = _ALT_READING_RE.sub(lambda m: " " + m.group(1).replace("/", " ") + " ", text)
    text = _UNREADABLE_RE.sub(" ", text)
    text = _LINE_PREFIX_RE.sub("", text)
    return _MARKDOWN_NOISE_RE.sub(" ", text)


def _phrase_tokens(phrase: str) -> list[str]:
    """Lấy token của một cụm: bỏ dấu ./- ở cuối và token một ký tự (trừ số, `SINGLE_CHAR_KEEP`)."""
    tokens: list[str] = []
    for raw in _TOKEN_RE.findall(phrase):
        token = raw.rstrip(".-")
        if not token:
            continue
        if len(token) == 1 and not token.isdigit() and token not in SINGLE_CHAR_KEEP:
            continue
        tokens.append(token)
    return tokens


def tokenize(text: str) -> list[str]:
    """Tách văn bản thành unigram (theo thứ tự) rồi bigram `a_b` của các token liền kề cùng cụm."""
    unigrams: list[str] = []
    bigrams: list[str] = []
    for phrase in _PHRASE_SPLIT_RE.split(_normalize(text)):
        tokens = _phrase_tokens(phrase)
        unigrams.extend(tokens)
        bigrams.extend(f"{left}_{right}" for left, right in zip(tokens, tokens[1:], strict=False))
    return unigrams + bigrams
