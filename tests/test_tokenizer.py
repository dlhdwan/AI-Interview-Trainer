"""Unit tests cho bộ tách từ BM25 trong `src.knowledge.tokenizer`."""

import unicodedata

from src.knowledge.tokenizer import TOKENIZER_ID, tokenize


def test_tokenizer_id_constant() -> None:
    """TOKENIZER_ID khớp phiên bản tách âm tiết + bigram v2."""
    assert TOKENIZER_ID == "vi_syllable_bigram_v2"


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


def test_tokenize_keeps_technical_single_char_tokens_and_bigrams() -> None:
    """T4: giữ các chữ cái kỹ thuật đơn C, R, k, Q, V và sinh bigram đúng theo cụm."""
    tokens_cr = tokenize("C và R")
    for expected in ("c", "r", "c_và", "và_r"):
        assert expected in tokens_cr

    tokens_k = tokenize("chọn k láng giềng gần nhất")
    for expected in ("k", "chọn_k", "k_láng"):
        assert expected in tokens_k

    tokens_qkv = tokenize("Q, K, V trong attention")
    for expected in ("q", "k", "v"):
        assert expected in tokens_qkv
    assert "q_k" not in tokens_qkv


def test_tokenize_drops_non_technical_single_chars_and_bridges_bigrams() -> None:
    """T4: chữ cái đơn ngoài danh sách vẫn bị bỏ và bigram vẫn nối qua từ bị bỏ."""
    assert tokenize("a") == []
    assert tokenize("x") == []

    tokens_vi = tokenize("ý tưởng ở đây")
    assert "ý" not in tokens_vi
    assert "ở" not in tokens_vi
    assert "tưởng" in tokens_vi

    assert "dùng_để" in tokenize("dùng a để")


def test_tokenize_multi_char_technical_terms_do_not_emit_isolated_single_chars() -> None:
    """T4: token kỹ thuật dài >= 2 ký tự không bị tách thành chữ cái đơn đứng riêng."""
    tokens = tokenize("C++, C#, k-fold, k-NN, L1, L2")
    for expected in ("c++", "c#", "k-fold", "k-nn", "l1", "l2"):
        assert expected in tokens
    assert "c" not in tokens
    assert "k" not in tokens


def test_tokenize_single_char_case_insensitive_and_digits_kept() -> None:
    """T4: chữ cái kỹ thuật đơn không phân biệt hoa/thường và chữ số đơn vẫn giữ."""
    assert tokenize("R") == tokenize("r") == ["r"]
    assert tokenize("7") == ["7"]
