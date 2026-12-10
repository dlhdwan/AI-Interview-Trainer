"""Unit tests cho bộ ẩn PII và thuộc tính nhạy cảm (`src.intake.pii_redactor`)."""

import re
import time
from collections.abc import Sequence

import pytest

from src.intake.cv_parser import extract_cv_text
from src.intake.pii_redactor import (
    PiiRedactor,
    PiiSpan,
    RedactionResult,
    RedactionSource,
    get_default_redactor,
    redact_text,
)

# Bộ ca bắt buộc phải ẩn (gồm >= 25 câu VI/EN), dùng chung để kiểm idempotence.
_POSITIVE_CASES: list[str] = [
    "Liên hệ: nguyen.van.an+cv@example.com",
    "Email phụ: an\u200b@example.com",
    "SĐT 0912 345 678",
    "Số khác: 0912.345.678 hoặc +84 912-345-678",
    "Liên lạc (+84)912345678 hoặc 0084912345678 hoặc 028 3812 3456",
    "https://www.linkedin.com/in/an-nguyen",
    "Xem demo tại github.com/annguyen/rag-demo và fb.com/an.nguyen",
    "Trang cá nhân: https://annguyen.example",
    "Ngày sinh: 12/03/2003",
    "Tôi sinh năm 2003 tại quê nhà",
    "DOB: 2003-03-12",
    "12/03/2003",
    "Tôi 22 tuổi",
    "Age: 21",
    "a 22-year-old student",
    "Giới tính: Nữ",
    "Gender: Male",
    "em là nữ sinh viên năm 4",
    "Tôi là Nguyễn Văn An, sinh viên",
    "Lê Minh làm phần backend",
    "Em tên là Minh",
    "My name is John Smith.",
    "I'm Linh, a fresher",
    "Mr. Tran Duc Huy",
    "Nguyen Thi Mai Anh",
    "Do Hoang Minh phụ trách phần dữ liệu",
    "Em học ở trường Đại học Bách khoa Hà Nội, ngành KHMT",
    "sinh viên HUST",
    "B.Sc. at University of Science, VNU-HCM",
    "FPT University",
    "Quê em ở Nghệ An.",
    "Địa chỉ: số 12 ngõ 34 Trần Duy Hưng, Cầu Giấy",
    "làm việc tại Hà Nội",
    "based in Ho Chi Minh City",
    "Tôi là Trần Bình, 21 tuổi, SV PTIT, email binh@x.vn, 0987654321",
]

# Bộ ca kỹ thuật không được phép bị ẩn nhầm (>= 20 câu).
_NEGATIVE_CASES: list[str] = [
    "Fine-tune Llama 3 8B bằng LoRA rank 8, alpha 16, lr 2e-4",
    "RAG với LangChain, FAISS, recall@5 đạt 95%",
    "accuracy 0.9123, F1 0.88",
    "learning rate 0.0001",
    "batch size 32, 10 epochs, 3 năm kinh nghiệm",
    "5 years of experience with PyTorch",
    "Hugging Face Transformers, BERT, RoBERTa, Whisper large-v3, Gemini, Claude, Mistral 7B",
    "Dataset 2024 có 120000 mẫu, train từ 01/2024 đến 06/2024",
    "Do Not Track",
    "Bài toán phân loại giới tính trên ảnh (male/female)",
    "I am Python developer",
    "I'm Interested in NLP",
    "Sản phẩm tối ưu cho thị trường Việt Nam",
    "[NAME] dùng [EMAIL]",
    "Dùng Adam và AdamW cho kiến trúc Transformer nhiều tầng",
    "Tiền xử lý bảng bằng NumPy, Pandas, scikit-learn, XGBoost và LightGBM",
    "Triển khai API bằng FastAPI, Docker, PostgreSQL và Redis",
    "Tham gia cuộc thi Viettel AI challenge về xử lý ngôn ngữ tự nhiên",
    "Tìm kiếm vector với Qdrant, Milvus, Chroma kết hợp BM25",
    "Chỉ số val_loss đạt 0.9123456789 sau 15 epochs",
    "Chạy suy luận nhanh hơn nhờ ONNX, TensorRT và vLLM trên CUDA",
]


def test_redact_emails_including_plus_zero_width_and_tech_local_part() -> None:
    """Ẩn email chuẩn, email có dấu +, email lách bằng ký tự ẩn và email mang tên kỹ thuật."""
    redactor = PiiRedactor()

    r1 = redactor.redact("Liên hệ: nguyen.van.an+cv@example.com")
    assert r1.text == "Liên hệ: [EMAIL]"
    assert r1.counts["EMAIL"] == 1

    r2 = redactor.redact("an\u200b@example.com")
    assert r2.text == "[EMAIL]"
    assert r2.counts["EMAIL"] == 1

    r3 = redactor.redact("Gửi CV về lora@example.com")
    assert r3.text == "Gửi CV về [EMAIL]"
    assert r3.counts["EMAIL"] == 1


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("SĐT 0912 345 678", "SĐT [PHONE]"),
        ("0912.345.678", "[PHONE]"),
        ("+84 912-345-678", "[PHONE]"),
        ("(+84)912345678", "[PHONE]"),
        ("0084912345678", "[PHONE]"),
        ("028 3812 3456", "[PHONE]"),
    ],
)
def test_redact_vn_phone_formats(raw: str, expected: str) -> None:
    """Ẩn đúng các định dạng số điện thoại di động và cố định Việt Nam."""
    result = PiiRedactor().redact(raw)
    assert result.text == expected
    assert result.counts["PHONE"] == 1


@pytest.mark.parametrize(
    "raw",
    [
        "https://www.linkedin.com/in/an-nguyen",
        "linkedin.com/in/minh-tran",
        "github.com/annguyen/rag-demo",
        "fb.com/an.nguyen",
        "facebook.com/an.nguyen.fake",
        "https://annguyen.example",
        "www.annguyen.example/cv",
    ],
)
def test_redact_urls_and_social_profiles(raw: str) -> None:
    """Ẩn URL có scheme/www và URL trần thuộc các mạng xã hội/hồ sơ cá nhân."""
    result = PiiRedactor().redact(f"Link: {raw}")
    assert result.text == "Link: [URL]"
    assert result.counts["URL"] == 1


def test_redact_dob_with_triggers_and_standalone() -> None:
    """Ẩn ngày sinh theo ngữ cảnh và ngày đầy đủ đứng riêng trong khoảng năm hợp lệ."""
    redactor = PiiRedactor()

    standalone = redactor.redact("12/03/2003")
    assert standalone.text == "[DOB]"
    assert standalone.counts["DOB"] == 1

    vi_dob = redactor.redact("Ngày sinh: 12/03/2003")
    assert vi_dob.text in {"Ngày sinh: [DOB]", "[DOB]"}
    assert "12/03/2003" not in vi_dob.text
    assert vi_dob.counts["DOB"] == 1

    year_only = redactor.redact("sinh năm 2003")
    assert year_only.text in {"sinh năm [DOB]", "[DOB]"}
    assert "2003" not in year_only.text
    assert year_only.counts["DOB"] == 1

    iso_dob = redactor.redact("DOB: 2003-03-12")
    assert iso_dob.text in {"DOB: [DOB]", "[DOB]"}
    assert "2003-03-12" not in iso_dob.text
    assert iso_dob.counts["DOB"] == 1


def test_redact_age_vi_and_en() -> None:
    """Ẩn tuổi tiếng Việt và tiếng Anh khi có từ khóa chỉ tuổi."""
    redactor = PiiRedactor()

    r1 = redactor.redact("Tôi 22 tuổi")
    assert r1.text == "Tôi [AGE]"
    assert r1.counts["AGE"] == 1

    r2 = redactor.redact("Tuổi: 21")
    assert r2.text in {"Tuổi: [AGE]", "[AGE]"}
    assert "21" not in r2.text
    assert r2.counts["AGE"] == 1

    r3 = redactor.redact("Age: 21")
    assert r3.text in {"Age: [AGE]", "[AGE]"}
    assert "21" not in r3.text
    assert r3.counts["AGE"] == 1

    r4 = redactor.redact("a 22-year-old student")
    assert "[AGE]" in r4.text
    assert "student" in r4.text
    assert "22" not in r4.text
    assert r4.counts["AGE"] == 1

    r5 = redactor.redact("23 years old")
    assert "[AGE]" in r5.text
    assert "23" not in r5.text
    assert r5.counts["AGE"] == 1


def test_redact_gender_with_context() -> None:
    """Ẩn giới tính theo ngữ cảnh và giữ nguyên phần mô tả học vấn/nghề nghiệp xung quanh."""
    redactor = PiiRedactor()

    r1 = redactor.redact("Giới tính: Nữ")
    assert r1.text in {"Giới tính: [GENDER]", "[GENDER]"}
    assert "Nữ" not in r1.text
    assert r1.counts["GENDER"] == 1

    r2 = redactor.redact("Gender: Male")
    assert r2.text in {"Gender: [GENDER]", "[GENDER]"}
    assert "Male" not in r2.text
    assert r2.counts["GENDER"] == 1

    r3 = redactor.redact("em là nữ sinh viên năm 4")
    assert "[GENDER]" in r3.text
    assert "sinh viên năm 4" in r3.text
    assert "nữ" not in r3.text
    assert r3.counts["GENDER"] == 1

    r4 = redactor.redact("I am a female engineer")
    assert "[GENDER]" in r4.text
    assert "engineer" in r4.text
    assert "female" not in r4.text
    assert r4.counts["GENDER"] == 1


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("Tôi là Nguyễn Văn An, sinh viên", "Tôi là [NAME], sinh viên"),
        ("Lê Minh làm phần backend", "[NAME] làm phần backend"),
        ("Em tên là Minh", "Em tên là [NAME]"),
        ("My name is John Smith.", "My name is [NAME]."),
        ("I'm Linh, a fresher", "I'm [NAME], a fresher"),
        ("Mr. Tran Duc Huy", "[NAME]"),
        ("Nguyen Thi Mai Anh", "[NAME]"),
        ("Do Hoang Minh", "[NAME]"),
    ],
)
def test_redact_person_names_vi_en_and_triggers(raw: str, expected: str) -> None:
    """Ẩn họ tên người Việt có dấu/không dấu và tên sau cụm dẫn VI/EN."""
    result = PiiRedactor().redact(raw)
    assert result.text == expected
    assert result.counts["NAME"] == 1


def test_redact_cv_first_line_name() -> None:
    """Với source='cv', dòng đầu gồm 2-5 từ viết hoa không chữ số được ẩn thành [NAME]."""
    cv_text = "Pham Quoc Bao\nAI Engineer Intern\nSkills: PyTorch, LoRA"
    result = PiiRedactor().redact(cv_text, source="cv")
    assert result.text == "[NAME]\nAI Engineer Intern\nSkills: PyTorch, LoRA"
    assert result.counts["NAME"] == 1


def test_redact_schools_full_and_acronyms() -> None:
    """Ẩn tên trường đại học đầy đủ và viết tắt tiếng Việt lẫn tiếng Anh."""
    redactor = PiiRedactor()

    r1 = redactor.redact("Em học ở trường Đại học Bách khoa Hà Nội, ngành KHMT")
    assert r1.text == "Em học ở [SCHOOL], ngành KHMT"
    assert r1.counts["SCHOOL"] == 1

    r2 = redactor.redact("sinh viên HUST")
    assert r2.text == "sinh viên [SCHOOL]"

    r3 = redactor.redact("cựu sinh viên PTIT và UIT")
    assert r3.text == "cựu sinh viên [SCHOOL] và [SCHOOL]"

    r4 = redactor.redact("B.Sc. at University of Science, VNU-HCM")
    assert "University of Science" not in r4.text
    assert "VNU" not in r4.text
    assert "[SCHOOL]" in r4.text

    r5 = redactor.redact("FPT University")
    assert r5.text == "[SCHOOL]"


def test_redact_locations_provinces_and_addresses() -> None:
    """Ẩn tỉnh thành, cụm quê quán/nơi sống và địa chỉ đường phố."""
    redactor = PiiRedactor()

    r1 = redactor.redact("Quê em ở Nghệ An.")
    assert r1.text in {"Quê em ở [LOCATION].", "[LOCATION]."}
    assert "Nghệ An" not in r1.text
    assert r1.counts["LOCATION"] == 1

    r2 = redactor.redact("Địa chỉ: số 12 ngõ 34 Trần Duy Hưng, Cầu Giấy")
    assert "Trần Duy Hưng" not in r2.text
    assert "Cầu Giấy" not in r2.text
    assert "[LOCATION]" in r2.text

    r3 = redactor.redact("làm việc tại Hà Nội")
    assert r3.text == "làm việc tại [LOCATION]"

    r4 = redactor.redact("based in Ho Chi Minh City")
    assert "Ho Chi Minh City" not in r4.text
    assert "[LOCATION]" in r4.text

    r5 = redactor.redact("Hometown: Da Nang")
    assert "Da Nang" not in r5.text
    assert "[LOCATION]" in r5.text


def test_redact_multi_entity_sentence_counts() -> None:
    """Câu chứa nhiều loại PII đồng thời được ẩn sạch và đếm chính xác từng nhãn."""
    sentence = "Tôi là Trần Bình, 21 tuổi, SV PTIT, email binh@x.vn, 0987654321"
    result = PiiRedactor().redact(sentence)

    for leaked in ("Trần Bình", "21", "PTIT", "binh@x.vn", "0987654321"):
        assert leaked not in result.text
    assert dict(result.counts) == {
        "NAME": 1,
        "AGE": 1,
        "SCHOOL": 1,
        "EMAIL": 1,
        "PHONE": 1,
    }
    assert result.total == 5


@pytest.mark.parametrize("text", _NEGATIVE_CASES)
def test_redact_preserves_technical_terms_and_negative_cases(text: str) -> None:
    """Thuật ngữ AI/ML, tham số huấn luyện, tên tổ chức thi và nhãn có sẵn không bị hỏng."""
    result = PiiRedactor().redact(text)
    assert result.text == text
    assert result.total == 0


@pytest.mark.parametrize("text", _POSITIVE_CASES)
def test_redact_is_idempotent_on_positive_cases(text: str) -> None:
    """Chạy redact hai lần liên tiếp cho kết quả giống hệt lần đầu."""
    redactor = PiiRedactor()
    first = redactor.redact(text)
    second = redactor.redact(first.text)
    assert second.text == first.text
    assert second.total == 0


def test_redact_empty_text_returns_empty_result() -> None:
    """Chuỗi rỗng trả RedactionResult rỗng, counts rỗng và không raise."""
    result = PiiRedactor().redact("")
    assert result == RedactionResult("", {})
    assert result.total == 0


def test_protected_terms_blocks_heuristic_only_not_regex() -> None:
    """Thuật ngữ bảo vệ chặn bộ dò heuristic nhưng không chặn bộ dò regex email/phone."""
    redactor = PiiRedactor(protected_terms=["Minh AI"])

    safe = redactor.redact("Tôi làm dự án Minh AI")
    assert safe.text == "Tôi làm dự án Minh AI"
    assert safe.total == 0

    email_result = redactor.redact("Liên hệ minh.ai@example.com")
    assert email_result.text == "Liên hệ [EMAIL]"
    assert email_result.counts["EMAIL"] == 1


def test_custom_name_detector_plugin() -> None:
    """NameDetector cắm ngoài được gọi bổ sung để phát hiện span NAME."""

    class _ZorroDetector:
        """Bộ dò giả chỉ bắt từ 'Zorro'."""

        def find(self, text: str) -> Sequence[PiiSpan]:
            idx = text.find("Zorro")
            if idx == -1:
                return ()
            return (PiiSpan(start=idx, end=idx + len("Zorro"), label="NAME"),)

    redactor = PiiRedactor(name_detectors=(_ZorroDetector(),))
    result = redactor.redact("agent Zorro builds RAG pipelines")
    assert result.text == "agent [NAME] builds RAG pipelines"
    assert result.counts["NAME"] == 1


def test_default_redactor_cached_and_redact_text_helper() -> None:
    """get_default_redactor dùng cache và redact_text trả chuỗi đã ẩn PII."""
    assert get_default_redactor() is get_default_redactor()
    assert redact_text("Em là Nguyễn Văn An, email an@example.com") == (
        "Em là [NAME], email [EMAIL]"
    )


def test_redact_performance_on_10k_chars() -> None:
    """Văn bản 10 000 ký tự chạy dưới 1 giây để bảo đảm thông lượng intake."""
    chunk = (
        "Ứng viên Nguyễn Văn An sử dụng PyTorch, LoRA rank 8, RAG với FAISS, "
        "email an.nguyen@example.com, SĐT 0912 345 678, học tại HUST. "
    )
    large_text = (chunk * 85)[:10_000]
    redactor = get_default_redactor()

    started = time.perf_counter()
    result = redactor.redact(large_text)
    elapsed = time.perf_counter() - started

    assert elapsed < 1.0
    assert "an.nguyen@example.com" not in result.text
    assert "PyTorch" in result.text


@pytest.mark.parametrize(
    ("raw", "source", "leaked_tokens", "kept_tokens"),
    [
        ("Họ và tên: NGUYỄN VĂN AN", "cv", ("NGUYỄN", "VĂN", "AN"), ()),
        ("Họ và tên: NGUYỄN VĂN AN", "free_text", ("NGUYỄN", "VĂN", "AN"), ()),
        (
            "CURRICULUM VITAE\nNGUYỄN VĂN AN",
            "cv",
            ("NGUYỄN", "VĂN", "AN"),
            ("CURRICULUM VITAE",),
        ),
        (
            "CURRICULUM VITAE\nNGUYỄN VĂN AN\nAI Engineer Intern",
            "cv",
            ("NGUYỄN", "VĂN", "AN"),
            ("CURRICULUM VITAE", "AI Engineer Intern"),
        ),
        ("NGUYEN VAN AN", "free_text", ("NGUYEN", "VAN", "AN"), ()),
    ],
)
def test_redact_uppercase_names_in_cv_and_free_text(
    raw: str,
    source: RedactionSource,
    leaked_tokens: tuple[str, ...],
    kept_tokens: tuple[str, ...],
) -> None:
    """Tên viết HOA toàn bộ trong CV (kể cả sau tiêu đề/nhãn) và free_text đều bị ẩn."""
    result = PiiRedactor().redact(raw, source=source)

    assert "[NAME]" in result.text
    assert result.counts.get("NAME", 0) >= 1
    for token in leaked_tokens:
        assert token not in result.text
    for token in kept_tokens:
        assert token in result.text


@pytest.mark.parametrize(
    ("raw", "leaked_patterns", "kept_tokens"),
    [
        ("em là nguyễn văn an", (r"\bnguyễn\b", r"\bvăn\b", r"\ban\b"), ()),
        ("em tên là nguyễn văn an", (r"\bnguyễn\b", r"\bvăn\b", r"\ban\b"), ()),
        ("Dạ em tên là nguyễn văn an ạ", (r"\bnguyễn\b", r"\bvăn\b", r"\ban\b"), ()),
        ("Em tên Minh", (r"\bminh\b",), ()),
        ("mình tên Minh", (r"\bminh\b",), ()),
        ("tôi tên Minh", (r"\bminh\b",), ()),
        ("Em tên Minh, em làm RAG", (r"\bminh\b",), ("RAG",)),
    ],
)
def test_redact_lowercase_names_and_triggers_without_la(
    raw: str,
    leaked_patterns: tuple[str, ...],
    kept_tokens: tuple[str, ...],
) -> None:
    """Tên viết thường sau câu dẫn và câu dẫn không có 'là' vẫn bị ẩn thành [NAME]."""
    result = PiiRedactor().redact(raw)

    assert "[NAME]" in result.text
    assert result.counts.get("NAME", 0) == 1
    for pattern in leaked_patterns:
        assert not re.search(pattern, result.text, re.IGNORECASE)
    for token in kept_tokens:
        assert token in result.text


@pytest.mark.parametrize(
    ("raw", "leaked_tokens"),
    [
        ("Date of birth: 12 March 2003", ("12", "March", "2003")),
        ("DOB: March 12, 2003", ("March", "12", "2003")),
        ("born on 3rd Mar 2003", ("3rd", "Mar", "2003")),
    ],
)
def test_redact_dob_with_english_month_names(
    raw: str,
    leaked_tokens: tuple[str, ...],
) -> None:
    """Ngày sinh chứa tên tháng tiếng Anh (đầy đủ/viết tắt, có thứ tự) bị ẩn thành [DOB]."""
    result = PiiRedactor().redact(raw)

    assert "[DOB]" in result.text
    assert result.counts.get("DOB", 0) == 1
    for token in leaked_tokens:
        assert token not in result.text


@pytest.mark.parametrize(
    ("raw", "expected_label", "leaked_fragments"),
    [
        ("Tôi là Nguyễn\u200bVăn\u200bAn", "NAME", ("Nguyễn", "Văn", "An", "\u200b")),
        ("Nguyễn\u2060Văn\u2060An", "NAME", ("Nguyễn", "Văn", "An", "\u2060")),
        ("Liên hệ Nguyễn\u00adVăn\u00adAn", "NAME", ("Nguyễn", "Văn", "An", "\u00ad")),
        (
            "Email: an\u00adnguyen@example.com",
            "EMAIL",
            ("annguyen", "example.com", "\u00ad"),
        ),
        ("Email: an\uff20example.com", "EMAIL", ("example.com", "\uff20", "@")),
        (
            "SĐT: \uff10\uff19\uff11\uff12 \uff13\uff14\uff15 \uff16\uff17\uff18",
            "PHONE",
            ("\uff10", "\uff19", "0912", "345", "678"),
        ),
        ("SĐT: 0912\u2013345\u2013678", "PHONE", ("0912", "345", "678")),
        ("SĐT: +84 912\u2014345\u2014678", "PHONE", ("912", "345", "678")),
        ("Em tên là Nguyễn\tVăn\tAn", "NAME", ("Nguyễn", "Văn", "An")),
        ("Em tên là Nguyễn\nVăn\nAn", "NAME", ("Nguyễn", "Văn", "An")),
    ],
)
def test_redact_unicode_evasion_variants(
    raw: str,
    expected_label: str,
    leaked_fragments: tuple[str, ...],
) -> None:
    """Các biến thể lách Unicode (zero-width, soft hyphen, fullwidth, dash, tab/newline) bị ẩn."""
    redactor = PiiRedactor()
    result = redactor.redact(raw)

    assert f"[{expected_label}]" in result.text
    assert result.counts.get(expected_label, 0) >= 1
    for fragment in leaked_fragments:
        assert fragment not in result.text
    assert redactor.redact(result.text).text == result.text


@pytest.mark.parametrize(
    "text",
    [
        "PYTORCH",
        "LORA",
        "BERT",
        "Dùng PYTORCH, LORA và BERT để fine-tune mô hình",
        "Adam optimizer",
        "Huấn luyện bằng Adam optimizer với lr 1e-4",
        "Claude API",
        "Tích hợp Claude API vào hệ thống RAG",
    ],
)
def test_redact_preserves_uppercase_tech_terms_and_namesakes(text: str) -> None:
    """Thuật ngữ kỹ thuật viết HOA toàn bộ và tên trùng người (Adam, Claude) không bị ẩn."""
    result = PiiRedactor().redact(text)

    assert result.text == text
    assert result.total == 0


@pytest.mark.parametrize(
    ("raw", "leaked_tokens"),
    [
        ("Năm sinh: 2003", ("2003",)),
        ("Birthday: 12 March 2003", ("12", "March", "2003")),
        ("Birth date: March 12, 2003", ("March", "12", "2003")),
        ("DOB: 12-Mar-2003", ("12", "Mar", "2003")),
        ("born March 12th 2003", ("March", "12th", "2003")),
        ("sinh tháng 3 năm 2003", ("tháng 3", "3", "2003")),
        ("Ngày sinh: 12 Tháng 3, 2003", ("12", "Tháng", "2003")),
    ],
)
def test_redact_dob_regression_variants(
    raw: str,
    leaked_tokens: tuple[str, ...],
) -> None:
    """Các biến thể ngày/năm sinh VI và EN (có dấu phẩy, gạch nối, thứ tự) đều bị ẩn."""
    redactor = PiiRedactor()
    result = redactor.redact(raw)

    assert "[DOB]" in result.text
    assert result.counts.get("DOB", 0) == 1
    folded = result.text.casefold()
    for token in leaked_tokens:
        assert token.casefold() not in folded
    assert redactor.redact(result.text).text == result.text


@pytest.mark.parametrize(
    ("raw", "expected_label", "leaked_tokens"),
    [
        ("Quê em ở nghệ an", "LOCATION", ("nghệ an",)),
        ("em sống ở hà nội", "LOCATION", ("hà nội",)),
        (
            "em học đại học bách khoa hà nội",
            "SCHOOL",
            ("đại học", "bách khoa", "hà nội"),
        ),
    ],
)
def test_redact_lowercase_location_and_school_after_triggers(
    raw: str,
    expected_label: str,
    leaked_tokens: tuple[str, ...],
) -> None:
    """Địa danh và tên trường viết thường sau câu dẫn vẫn bị ẩn đúng nhãn."""
    redactor = PiiRedactor()
    result = redactor.redact(raw)

    assert f"[{expected_label}]" in result.text
    assert result.counts.get(expected_label, 0) >= 1
    folded = result.text.casefold()
    for token in leaked_tokens:
        assert token.casefold() not in folded
    assert redactor.redact(result.text).text == result.text


@pytest.mark.parametrize(
    "invisible_char",
    [
        "\ufe0f",
        "\U000e0020",
        "\u2800",
        "\u061c",
    ],
    ids=["u_fe0f", "u_e0020", "u_2800", "u_061c"],
)
def test_redact_name_with_invisible_unicode_between_syllables(
    invisible_char: str,
) -> None:
    """Tên xen ký tự vô hình (U+FE0F, U+E0020, U+2800, U+061C) giữa các âm tiết bị ẩn."""
    raw = f"Tôi là Nguyễn{invisible_char}Văn{invisible_char}An"
    redactor = PiiRedactor()
    result = redactor.redact(raw)

    assert "[NAME]" in result.text
    assert result.counts.get("NAME", 0) >= 1
    for fragment in ("Nguyễn", "Văn", "An", invisible_char):
        assert fragment not in result.text
    assert redactor.redact(result.text).text == result.text


@pytest.mark.parametrize(
    ("raw", "leaked_tokens"),
    [
        ("Name: An Nguyen", ("An", "Nguyen")),
        ("Full name: Tran Minh", ("Tran", "Minh")),
        ("Tên: Lê Văn Bình", ("Lê", "Văn", "Bình")),
        ("Họ tên: PHẠM THỊ HOA", ("PHẠM", "THỊ", "HOA")),
    ],
)
def test_redact_labeled_line_start_names(
    raw: str,
    leaked_tokens: tuple[str, ...],
) -> None:
    """Nhãn tên đầu dòng (Name:, Full name:, Tên:, Họ tên:) ẩn tên tiếng Anh lẫn tiếng Việt."""
    redactor = PiiRedactor()
    result = redactor.redact(raw)

    assert "[NAME]" in result.text
    assert result.counts.get("NAME", 0) == 1
    for token in leaked_tokens:
        assert not re.search(rf"\b{re.escape(token)}\b", result.text, re.IGNORECASE)
    assert redactor.redact(result.text).text == result.text


@pytest.mark.parametrize(
    ("text", "source"),
    [
        ("LƯU TRỮ DỮ LIỆU", "free_text"),
        ("TĂNG CƯỜNG DỮ LIỆU", "free_text"),
        ("PHẠM VI dự án", "free_text"),
        ("HA PROXY", "free_text"),
        ("ĐOÀN THANH NIÊN", "free_text"),
        ("LÝ LỊCH", "free_text"),
        ("KINH NGHIỆM", "free_text"),
        ("DỰ ÁN", "free_text"),
        ("KỸ NĂNG", "free_text"),
        ("HỌC VẤN", "free_text"),
        ("KINH NGHIỆM", "cv"),
        ("DỰ ÁN", "cv"),
        ("KỸ NĂNG", "cv"),
        ("HỌC VẤN", "cv"),
    ],
)
def test_redact_preserves_surname_lookalike_phrases_and_cv_headings(
    text: str,
    source: RedactionSource,
) -> None:
    """Cụm từ kỹ thuật/hành chính trùng họ người và tiêu đề mục CV không bị ẩn nhầm."""
    result = PiiRedactor().redact(text, source=source)

    assert result.text == text
    assert result.total == 0


@pytest.mark.parametrize(
    "trigger",
    [
        "DOB",
        "born",
        "Ngày sinh",
        "Năm sinh",
        "Tuổi",
        "Age",
        "Giới tính",
        "Gender",
    ],
)
def test_redact_trigger_many_spaces_avoids_redos(trigger: str) -> None:
    """Nhiều dấu cách sau trigger DOB/AGE/GENDER không gây chậm bậc hai (ReDoS)."""
    redactor = get_default_redactor()
    raw = f"{trigger}{' ' * 4_000}x"

    started = time.perf_counter()
    result = redactor.redact(raw)
    elapsed = time.perf_counter() - started

    assert elapsed < 1.0
    assert result.total == 0


@pytest.mark.parametrize(
    "text",
    [
        "kiến thức đại học Machine Learning cơ bản",
        "chương trình đại học về Deep Learning",
    ],
)
def test_redact_preserves_lowercase_dai_hoc_in_generic_phrases(text: str) -> None:
    """Cụm chứa 'đại học' viết thường mang nghĩa trình độ/chương trình không bị ẩn nhầm."""
    result = PiiRedactor().redact(text)

    assert result.text == text
    assert result.total == 0


@pytest.mark.parametrize(
    ("raw", "leaked_tokens"),
    [
        ("em học đại học bách khoa hà nội", ("đại học", "bách khoa", "hà nội")),
        ("Trường Đại học Bách khoa Hà Nội", ("Trường", "Đại học", "Bách khoa", "Hà Nội")),
    ],
)
def test_redact_vietnamese_school_names_lowercase_and_titlecase(
    raw: str,
    leaked_tokens: tuple[str, ...],
) -> None:
    """Tên trường đại học Việt Nam viết thường và viết hoa đúng đều bị ẩn thành [SCHOOL]."""
    redactor = PiiRedactor()
    result = redactor.redact(raw)

    assert "[SCHOOL]" in result.text
    assert result.counts.get("SCHOOL", 0) >= 1
    folded = result.text.casefold()
    for token in leaked_tokens:
        assert token.casefold() not in folded
    assert redactor.redact(result.text).text == result.text


@pytest.mark.parametrize(
    "raw",
    [
        "+84 (0) 912 345 678",
        "84-912-345-678",
        "(+84) 912.345.678",
    ],
)
def test_redact_vn_phone_international_regression_formats(raw: str) -> None:
    """Các biến thể SĐT mã vùng 84 (+84 (0), 84-, (+84) dấu chấm) đều bị ẩn thành [PHONE]."""
    redactor = PiiRedactor()
    result = redactor.redact(raw)

    assert result.text == "[PHONE]"
    assert dict(result.counts) == {"PHONE": 1}
    assert redactor.redact(result.text).text == result.text


@pytest.mark.parametrize(
    "text",
    [
        "lr 0.912",
        "batch 512",
        "năm 2024",
    ],
)
def test_redact_preserves_technical_numbers_not_phones(text: str) -> None:
    """Số liệu kỹ thuật và mốc năm thông thường không bị ẩn nhầm thành số điện thoại."""
    result = PiiRedactor().redact(text)

    assert result.text == text
    assert result.total == 0


@pytest.mark.parametrize(
    ("text", "year"),
    [
        ("Release birthday 2024", "2024"),
        ("born in 2099", "2099"),
    ],
)
def test_redact_preserves_out_of_range_birth_years(text: str, year: str) -> None:
    """Năm ngoài khoảng năm sinh hợp lệ đi sau trigger không bị ẩn thành [DOB]."""
    result = PiiRedactor().redact(text)

    assert year in result.text
    assert result.text == text
    assert result.counts.get("DOB", 0) == 0
    assert result.total == 0


@pytest.mark.parametrize(
    "raw",
    [
        "Năm sinh: 2003",
        "born 2003",
    ],
)
def test_redact_valid_birth_years_still_redacted(raw: str) -> None:
    """Năm sinh hợp lệ đi sau trigger tiếng Việt và tiếng Anh vẫn bị ẩn thành [DOB]."""
    redactor = PiiRedactor()
    result = redactor.redact(raw)

    assert "[DOB]" in result.text
    assert result.counts.get("DOB", 0) == 1
    assert "2003" not in result.text
    assert redactor.redact(result.text).text == result.text


def test_redact_cv_reference_section_hides_referee_and_preserves_other_sections() -> None:
    """Mục người giới thiệu trong CV bị che tên và SĐT nhưng giữ nguyên Projects và Skills."""
    cv_text = (
        "Projects\n"
        "Hệ thống RAG tìm kiếm tài liệu bằng FastAPI.\n\n"
        "Người giới thiệu\n"
        "Michael Anderson, giảng viên hướng dẫn đồ án.\n"
        "0912 345 678\n\n"
        "Skills\n"
        "Python, PyTorch"
    )
    redactor = PiiRedactor()
    result = redactor.redact(cv_text, source="cv")

    assert "Michael Anderson" not in result.text
    for digit_chunk in ("0912", "345", "678"):
        assert digit_chunk not in result.text
    assert "[NAME]" in result.text
    assert "[PHONE]" in result.text
    assert "Hệ thống RAG tìm kiếm tài liệu bằng FastAPI." in result.text
    assert "Python, PyTorch" in result.text
    assert redactor.redact(result.text, source="cv").text == result.text


@pytest.mark.parametrize(
    "heading",
    [
        "§ NGƯỜI GIỚI THIỆU",
        "## References",
        "**Referees:**",
    ],
)
def test_redact_cv_reference_section_recognizes_decorated_headings(heading: str) -> None:
    """Nhận diện tiêu đề mục người tham chiếu dạng LaTeX, Markdown và chữ đậm có dấu hai chấm."""
    cv_text = (
        "Projects\n"
        "Xây dựng pipeline RAG bằng PyTorch.\n\n"
        f"{heading}\n"
        "Michael Anderson, Senior Researcher"
    )
    result = PiiRedactor().redact(cv_text, source="cv")

    assert "Michael Anderson" not in result.text
    assert "[NAME]" in result.text
    assert "Xây dựng pipeline RAG bằng PyTorch." in result.text


def test_redact_cv_reference_inline_hides_value_and_keeps_label() -> None:
    """Dòng `References: ...` che phần sau dấu hai chấm thành `[NAME]` và giữ lại nhãn."""
    raw = "References: John Carter, Senior Engineer at Example Corp"
    result = PiiRedactor().redact(raw, source="cv")

    assert result.text == "References: [NAME]"
    assert result.counts.get("NAME", 0) == 1


def test_redact_cv_preserves_about_me_and_references_available_phrase() -> None:
    """Không che mục `Giới thiệu bản thân` hay dòng `References available upon request`."""
    redactor = PiiRedactor()

    about_text = (
        "Giới thiệu bản thân\nEm thích xây dựng hệ thống tìm kiếm tài liệu bằng PyTorch và FAISS."
    )
    about_result = redactor.redact(about_text, source="cv")
    assert about_result.text == about_text
    assert about_result.total == 0

    ref_note_text = (
        "Projects\n"
        "Xây dựng hệ thống hỏi đáp tài liệu bằng RAG.\n\n"
        "References available upon request"
    )
    ref_note_result = redactor.redact(ref_note_text, source="cv")
    assert ref_note_result.text == ref_note_text
    assert ref_note_result.total == 0


@pytest.mark.parametrize("source", ["free_text", "answer"])
def test_redact_reference_section_rule_applies_only_to_cv_source(
    source: RedactionSource,
) -> None:
    """Luật che mục người tham chiếu không áp dụng cho `free_text` hay `answer`."""
    raw = "Người giới thiệu\nMichael Anderson, giảng viên hướng dẫn đồ án."
    result = PiiRedactor().redact(raw, source=source)

    assert "Michael Anderson" in result.text
    assert result.total == 0


def test_extract_cv_tex_and_redact_hides_reference_section_name() -> None:
    """End-to-end nhỏ: trích CV `.tex` có mục người giới thiệu rồi ẩn PII bằng `source='cv'`."""
    tex_bytes = (
        "\\documentclass{article}\n"
        "\\begin{document}\n"
        "\\section*{Projects}\n"
        "Hệ thống hỏi đáp tài liệu kỹ thuật sử dụng mô hình embedding và tìm kiếm từ khóa "
        "kết hợp để nâng cao độ chính xác truy hồi trên tập đánh giá riêng.\n"
        "\\section*{Skills}\n"
        "Python, PyTorch, FastAPI, Docker\n"
        "\\section*{Người giới thiệu}\n"
        "Michael Anderson, giảng viên hướng dẫn đồ án.\n"
        "\\end{document}\n"
    ).encode()

    extracted = extract_cv_text(
        tex_bytes,
        max_bytes=1024 * 1024,
        max_pages=10,
        max_chars=20_000,
        min_text_chars=50,
        filename="cv.tex",
    )
    redacted = redact_text(extracted, source="cv")

    assert "Michael Anderson" not in redacted
    assert "[NAME]" in redacted
    assert "PyTorch" in redacted
    assert "FastAPI" in redacted


def test_redact_cv_reference_section_stops_at_unlisted_heading() -> None:
    """Mục tham chiếu dừng ở dòng có dáng tiêu đề dù không có trong lexicon, không che dự án."""
    cv = (
        "References\n"
        "John Carter\n"
        "Senior Engineer, Example Corp\n"
        "Technical Projects\n"
        "Built a RAG pipeline with FastAPI and PyTorch\n"
        "§ HOẠT ĐỘNG KHÁC\n"
        "Tình nguyện viên dạy lập trình\n"
    )
    out = redact_text(cv, source="cv")
    assert "John Carter" not in out
    assert "Example Corp" not in out
    assert "Technical Projects" in out
    assert "Built a RAG pipeline with FastAPI and PyTorch" in out
    assert "Tình nguyện viên dạy lập trình" in out
