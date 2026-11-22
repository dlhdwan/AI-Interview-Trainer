"""Unit tests cho bộ tách từ BM25 trong `src.knowledge.tokenizer`."""

import unicodedata

from src.knowledge.tokenizer import TOKENIZER_ID, tokenize


def test_tokenizer_id_constant() -> None:
    """TOKENIZER_ID khớp phiên bản tách âm tiết + bigram v1."""
    assert TOKENIZER_ID == "vi_syllable_bigram_v1"


def test_tokenize_mixed_english_vietnamese_generates_unigrams_and_bigrams() -> None:
    """Văn bản trộn Việt-Anh sinh đủ unigram và bigram trong cùng cụm."""
    tokens = tokenize("Data Leakage là gì?")

    for expected in ("data", "leakage", "là", "gì", "data_leakage", "leakage_là"):
        assert expected in tokens


def test_tokenize_vietnamese_bigrams_and_nfc_nfd_equivalence() -> None:
    """Chuỗi tiếng Việt dạng NFD và NFC cho cùng kết quả và sinh bigram ghép âm tiết."""
    nfc_text = unicodedata.normalize("NFC", "Rò rỉ dữ liệu")
    nfd_text = unicodedata.normalize("NFD", "Rò rỉ dữ liệu")

    nfc_tokens = tokenize(nfc_text)
    nfd_tokens = tokenize(nfd_text)

    assert nfc_tokens == nfd_tokens
    assert "rò_rỉ" in nfc_tokens
    assert "dữ_liệu" in nfc_tokens


def test_tokenize_preserves_technical_terms_and_breaks_bigrams_on_punctuation() -> None:
    """Giữ nguyên thuật ngữ đặc biệt như C++, F1-score, k-fold, GPT-4 và ngắt cụm ở dấu phẩy."""
    tokens = tokenize("C++, F1-score, k-fold, GPT-4, Node.js, C#")

    for expected in ("c++", "f1-score", "k-fold", "gpt-4", "node.js", "c#"):
        assert expected in tokens
    assert "c++_f1-score" not in tokens
    assert "f1-score_k-fold" not in tokens


def test_tokenize_handles_unreadable_markers_and_markdown_syntax() -> None:
    """Bỏ [?], giữ cả hai phương án trong [?: a / b] và loại bỏ ký hiệu markdown."""
    tokens = tokenize("## [?] **mô hình** `[?: LoRA / Lora]`")

    assert "?" not in tokens
    assert "mô" in tokens
    assert "hình" in tokens
    assert "lora" in tokens
    assert "##" not in tokens
    assert "**" not in tokens


def test_tokenize_edge_cases_empty_single_char_and_digit() -> None:
    """Chuỗi rỗng và 1 chữ cái bị bỏ; 1 chữ số vẫn được giữ lại."""
    assert tokenize("") == []
    assert tokenize("   \n\t  ") == []
    assert tokenize("a") == []
    assert tokenize("7") == ["7"]


def test_tokenize_is_deterministic() -> None:
    """Gọi tokenize nhiều lần trên cùng chuỗi luôn trả kết quả giống hệt nhau."""
    sample = "So sánh Precision, Recall và F1-score khi dữ liệu mất cân bằng."
    assert tokenize(sample) == tokenize(sample)
