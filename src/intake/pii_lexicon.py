"""Dữ liệu tĩnh cho bộ ẩn PII: họ Việt, tỉnh thành, từ khóa trường học, từ dừng.

Chỉ chứa dữ liệu, không chứa logic ẩn PII (logic nằm ở `pii_redactor.py`).
"""

import unicodedata
from typing import Final


def strip_accents(text: str) -> str:
    """Bỏ dấu tiếng Việt (đ thành d) để sinh biến thể không dấu."""
    decomposed = unicodedata.normalize("NFD", text.replace("đ", "d").replace("Đ", "D"))
    return unicodedata.normalize(
        "NFC", "".join(ch for ch in decomposed if unicodedata.category(ch) != "Mn")
    )


# --- Họ người Việt ---
_SURNAMES_ACCENTED: Final[tuple[str, ...]] = (
    "Nguyễn", "Trần", "Lê", "Phạm", "Hoàng", "Huỳnh", "Phan", "Vũ", "Võ", "Đặng", "Bùi",
    "Đỗ", "Hồ", "Ngô", "Dương", "Lý", "Đinh", "Đoàn", "Trịnh", "Lâm", "Mai", "Tô", "Trương",
    "Hà", "Cao", "Lưu", "Tạ", "Châu", "Quách", "Thái", "Đào", "Lương", "Phùng", "Kiều",
    "Triệu", "Tăng", "Diệp",
)  # fmt: skip

# Họ mà bản không dấu dễ trùng nghĩa khác (Do, Le, Ho, Mai, Cao...): cần ràng buộc chặt hơn.
VN_SURNAMES_AMBIGUOUS: Final[frozenset[str]] = frozenset(
    {
        "Do",
        "Le",
        "Ho",
        "Ly",
        "Vu",
        "Mai",
        "Ha",
        "Cao",
        "To",
        "Lam",
        "Ta",
        "Vo",
        "Ngo",
        "Dang",
        "Thai",
        "Chau",
        "Dao",
    }  # fmt: skip
)

VN_SURNAMES: Final[frozenset[str]] = frozenset(
    set(_SURNAMES_ACCENTED) | {strip_accents(name) for name in _SURNAMES_ACCENTED}
)

# Họ có thể đứng một mình trước 1-3 âm tiết viết hoa (dạng có dấu hoặc không dấu không mơ hồ).
VN_SURNAMES_UNAMBIGUOUS: Final[frozenset[str]] = VN_SURNAMES - VN_SURNAMES_AMBIGUOUS
# Họ mơ hồ cần >= 2 âm tiết viết hoa theo sau.
VN_SURNAMES_NEED_MORE: Final[frozenset[str]] = VN_SURNAMES & VN_SURNAMES_AMBIGUOUS

# --- Tỉnh, thành (63 tỉnh cũ + tên sau sáp nhập 2025 + thành phố lớn) ---
_PROVINCES_ACCENTED: Final[tuple[str, ...]] = (
    "Hà Nội", "Hồ Chí Minh", "Đà Nẵng", "Hải Phòng", "Cần Thơ", "Huế", "An Giang",
    "Bà Rịa", "Vũng Tàu", "Bắc Giang", "Bắc Kạn", "Bạc Liêu", "Bắc Ninh", "Bến Tre",
    "Bình Định", "Bình Dương", "Bình Phước", "Bình Thuận", "Cà Mau", "Cao Bằng", "Đắk Lắk",
    "Đắk Nông", "Điện Biên", "Đồng Nai", "Đồng Tháp", "Gia Lai", "Hà Giang", "Hà Nam",
    "Hà Tĩnh", "Hải Dương", "Hậu Giang", "Hòa Bình", "Hưng Yên", "Khánh Hòa", "Kiên Giang",
    "Kon Tum", "Lai Châu", "Lâm Đồng", "Lạng Sơn", "Lào Cai", "Long An", "Nam Định",
    "Nghệ An", "Ninh Bình", "Ninh Thuận", "Phú Thọ", "Phú Yên", "Quảng Bình", "Quảng Nam",
    "Quảng Ngãi", "Quảng Ninh", "Quảng Trị", "Sóc Trăng", "Sơn La", "Tây Ninh", "Thái Bình",
    "Thái Nguyên", "Thanh Hóa", "Thừa Thiên Huế", "Tiền Giang", "Trà Vinh", "Tuyên Quang",
    "Vĩnh Long", "Vĩnh Phúc", "Yên Bái", "Nha Trang", "Biên Hòa", "Thủ Đức", "Đà Lạt",
    "Quy Nhơn", "Buôn Ma Thuột", "Hạ Long", "Sài Gòn", "Phan Thiết", "Cam Ranh",
)  # fmt: skip

_PROVINCE_EXTRA_VARIANTS: Final[tuple[str, ...]] = (
    "TP.HCM", "TP. HCM", "TP HCM", "TPHCM", "TP.Hồ Chí Minh", "TP. Hồ Chí Minh",
    "TP Hồ Chí Minh", "Thành phố Hồ Chí Minh", "HCMC", "HCM City", "Hanoi", "Saigon",
    "Ho Chi Minh City", "Ho Chi Minh", "Haiphong", "Da Nang", "Danang", "Can Tho", "Dak Lak",
    "Dak Nong", "Thua Thien Hue", "Ba Ria", "Vung Tau",
)  # fmt: skip

# Không sinh biến thể không dấu cho tên dễ trùng tên riêng hoặc từ thường (Huế, Vinh...).
_NO_ACCENT_VARIANT: Final[frozenset[str]] = frozenset({"Huế", "Sài Gòn"})

VN_PROVINCES_AND_CITIES: Final[frozenset[str]] = frozenset(
    set(_PROVINCES_ACCENTED)
    | {strip_accents(name) for name in _PROVINCES_ACCENTED if name not in _NO_ACCENT_VARIANT}
    | set(_PROVINCE_EXTRA_VARIANTS)
    | {"Saigon", "Sai Gon"}
)

# Từ chỉ đơn vị hành chính/đường phố (viết thường), dùng đọc cụm địa chỉ.
ADMIN_WORDS: Final[frozenset[str]] = frozenset(
    {
        "phường",
        "quận",
        "huyện",
        "xã",
        "thị",
        "trấn",
        "thành",
        "phố",
        "tỉnh",
        "đường",
        "ngõ",
        "ngách",
        "hẻm",
        "kiệt",
        "số",
        "tp",
        "tp.",
        "khu",
        "tổ",
        "thôn",
        "xóm",
        "ấp",
    }  # fmt: skip
)

STREET_WORDS: Final[tuple[str, ...]] = ("đường", "phố", "ngõ", "ngách", "hẻm", "kiệt")

# --- Trường học ---
SCHOOL_KEYWORDS_VI: Final[tuple[str, ...]] = (
    "Đại học", "Đại Học", "ĐẠI HỌC", "ĐH", "Học viện", "Học Viện", "Cao đẳng", "Cao Đẳng",
    "THPT", "THCS",
)  # fmt: skip
SCHOOL_KEYWORDS_EN: Final[tuple[str, ...]] = (
    "University", "Institute of Technology", "College", "Academy",
)  # fmt: skip
SCHOOL_ACRONYMS: Final[tuple[str, ...]] = (
    "HUST", "UET", "VNU-HCM", "VNU-HN", "VNU", "PTIT", "UIT", "HCMUS", "HCMUT", "HCMUTE",
    "HCMUE", "USTH", "NEU", "FTU", "RMIT", "UEH", "TDTU", "DUT", "ĐHBK", "ĐHQG", "BKHN",
    "HUCE", "HUMG", "HAUI", "TLU", "VKU", "UEL", "ULIS", "HNUE", "KMA", "HVKTQS",
)  # fmt: skip
SCHOOL_NAMES: Final[tuple[str, ...]] = (
    "Bách Khoa", "Bách khoa", "FPT University", "Ngoại Thương", "Ngoại thương",
    "Kinh tế Quốc dân", "Bưu chính Viễn thông",
)  # fmt: skip

# Từ (viết thường) kết thúc cụm tên trường theo sau từ khóa tiếng Việt.
SCHOOL_STOPWORDS_VI: Final[frozenset[str]] = frozenset(
    {
        "năm",
        "ngành",
        "chuyên",
        "với",
        "từ",
        "khi",
        "em",
        "tôi",
        "mình",
        "là",
        "được",
        "gpa",
        "và",
        "tại",
        "ở",
        "vào",
        "đang",
        "đã",
        "sau",
        "nhưng",
        "có",
        "cho",
        "để",
        "của",
        "thì",
        "hiện",
    }  # fmt: skip
)

# --- Từ viết hoa thường gặp nhưng không phải tên người ---
ENGLISH_STOPWORDS_CAPITALIZED: Final[frozenset[str]] = frozenset(
    {
        "Not",
        "The",
        "This",
        "That",
        "These",
        "Those",
        "You",
        "We",
        "It",
        "In",
        "On",
        "For",
        "And",
        "Or",
        "But",
        "With",
        "At",
        "As",
        "A",
        "Of",
        "To",
        "My",
        "Our",
        "Your",
        "Interested",
        "Passionate",
        "Currently",
        "Also",
        "Looking",
        "Hoping",
        "Excited",
        "Eager",
        "Motivated",
        "Seeking",
        "Working",
        "Studying",
        "Learning",
        "Building",
        "Responsible",
        "Familiar",
        "Experienced",
        "Fresher",
        "Intern",
        "Student",
        "Graduate",
        "Developer",
        "Engineer",
        "Scientist",
        "Researcher",
        "Analyst",
        "Junior",
        "Senior",
        "Data",
        "Machine",
        "Software",
        "Backend",
        "Frontend",
        "Fullstack",
        "Artificial",
        "Intelligence",
        "Technical",
        "Summary",
        "Profile",
        "Resume",
        "Curriculum",
        "Vitae",
        "Skills",
        "Experience",
        "Education",
        "Projects",
        "Project",
        "Contact",
        "Objective",
        "Track",
        "Vietnamese",
        "Vietnam",
        "English",
        "Japanese",
        "Korean",
        "Chinese",
        "Great",
        "Good",
        "Very",
        "Really",
        "Just",
        "Still",
        "Now",
        "Here",
        "There",
        "What",
        "How",
        "Why",
        "When",
        "Where",
        "Who",
        "Yes",
        "No",
        "Please",
        "Thanks",
        "Hello",
        "Hi",
        "Sinh",
        "Kỹ",
        "Nhà",
        "Người",
        "Và",
        "Là",
        "Một",
        "Các",
        "Những",
        "Thực",
        "Lập",
        "Học",
        "Dự",
        "Hệ",
        "Xây",
        "Làm",
        "Chuyên",
        "Tôi",
        "Em",
        "Mình",
        "Rất",
        "Đang",
        "Đã",
        "Hiện",
        "Với",
        "Cho",
        "Của",
        "Trong",
    }  # fmt: skip
)

NAME_STOPWORDS_FOLDED: Final[frozenset[str]] = frozenset(
    word.casefold() for word in ENGLISH_STOPWORDS_CAPITALIZED
)

# Họ (đã casefold) dùng cho bộ dò tên không phân biệt hoa/thường.
VN_SURNAMES_UNAMBIGUOUS_FOLDED: Final[frozenset[str]] = frozenset(
    name.casefold() for name in VN_SURNAMES_UNAMBIGUOUS
)
VN_SURNAMES_NEED_MORE_FOLDED: Final[frozenset[str]] = frozenset(
    name.casefold() for name in VN_SURNAMES_NEED_MORE
)

# Từ chức năng thường gặp (đã casefold) làm dừng phần tên viết thường sau câu dẫn
# ("em tên là minh và em làm RAG", "tên là nguyễn văn an ạ"). Cộng thêm NAME_STOPWORDS_FOLDED.
NAME_BREAK_WORDS_FOLDED: Final[frozenset[str]] = frozenset(
    {
        "ạ",
        "à",
        "ơi",
        "nhé",
        "nha",
        "nhỉ",
        "dạ",
        "vâng",
        "ừ",
        "thì",
        "nhưng",
        "vì",
        "nên",
        "để",
        "gì",
        "nào",
        "sao",
        "đây",
        "đó",
        "kia",
        "đến",
        "từ",
        "ở",
        "tại",
        "vừa",
        "mới",
        "sẽ",
        "muốn",
        "xin",
        "chào",
        "năm",
        "ngành",
        "ty",
        "viên",
        "quê",
        "sống",
        "hiện",
        "đang",
        "đã",
        "cũng",
        "còn",
        "nữa",
        "rồi",
        "luôn",
        "học",
        "làm",
        "yêu",
        "thích",
        "mong",
        "có",
        "không",
        "chưa",
        "được",
        "bị",
        "ra",
        "vào",
        "lên",
        "xuống",
        "khi",
        "nếu",
        "mà",
        "hay",
        "hoặc",
        "and",
        "from",
        "i",
        "am",
        "is",
        "are",
        "was",
        "so",
        "if",
        "then",
        "by",
        "about",
        "have",
        "has",
        "do",
        "did",
        "currently",
        "graduated",
        "live",
        "lives",
        "study",
        "studies",
        "work",
        "works",
        "want",
        "wants",
        "love",
        "like",
        "build",
        "thank",
        "thanks",
        "hello",
        "hi",
        "here",
        "also",
        "who",
        "which",
        "that",
        "where",
        "when",
    }  # fmt: skip
)

# Cặp hai từ đầu (đã casefold) bắt đầu bằng một họ nhưng là cụm thông dụng, không phải tên
# (ví dụ tiêu đề CV viết hoa "ĐÀO TẠO", "HỒ SƠ").
NOT_NAME_PHRASES_FOLDED: Final[frozenset[str]] = frozenset(
    {
        "đào tạo",
        "hồ sơ",
        "lâm sàng",
        "cao học",
        "cao đẳng",
        "mai sau",
        "lý thuyết",
        "lý do",
        "thái độ",
        "đỗ xe",
        "dao động",
        "dao kéo",
        "thái lan",
        "ha noi",
        "hà nội",
        "lưu trữ",
        "lưu lượng",
        "tăng cường",
        "tăng trưởng",
        "đoàn thanh niên",
        "đoàn kết",
        "phạm vi",
        "lý lịch",
        "ha proxy",
        "le net",
        "mai ai",
        "dao vote",
        "dinh dưỡng",
        "dương tính",
        "lương thưởng",
        "lương khởi điểm",
        "mục tiêu",
        "giải thưởng",
        "chứng chỉ",
        "thông tin",
        "giới thiệu",
        "hoạt động",
        "kinh nghiệm",
        "kỹ năng",
        "học vấn",
        "sở thích",
        "ngoại ngữ",
    }  # fmt: skip
)

# Dòng tiêu đề đầu CV, bỏ qua khi tìm dòng chứa họ tên ("CURRICULUM VITAE", "HỒ SƠ ỨNG VIÊN").
CV_TITLE_LINES_FOLDED: Final[frozenset[str]] = frozenset(
    {
        "curriculum vitae",
        "cv",
        "resume",
        "résumé",
        "my cv",
        "my resume",
        "sơ yếu lý lịch",
        "hồ sơ ứng viên",
        "hồ sơ ứng tuyển",
        "thông tin cá nhân",
        "personal information",
        "personal details",
        "profile",
        "thông tin liên hệ",
        "contact",
        "contact information",
        "mục tiêu nghề nghiệp",
        "mục tiêu",
        "hoạt động ngoại khóa",
        "hoạt động ngoại khoá",
        "chứng chỉ",
        "giải thưởng",
        "sở thích",
        "ngoại ngữ",
        "kinh nghiệm làm việc",
        "kinh nghiệm",
        "kỹ năng",
        "học vấn",
        "dự án",
        "giới thiệu bản thân",
        "thông tin thêm",
        "lý lịch",
        "lý lịch trích ngang",
        "career objective",
        "objective",
        "summary",
        "education",
        "skills",
        "experience",
        "work experience",
        "projects",
        "certifications",
        "awards",
        "interests",
        "languages",
    }  # fmt: skip
)

# Tiêu đề mục người tham chiếu/giới thiệu trong CV: mọi dòng của mục này là PII của người thứ ba
# (họ tên, chức danh, nơi làm việc, liên hệ) và hệ thống không cần (chỉ lấy dự án và kỹ năng).
CV_REFERENCE_HEADINGS_FOLDED: Final[frozenset[str]] = frozenset(
    {
        "references",
        "reference",
        "referees",
        "referee",
        "người giới thiệu",
        "người tham chiếu",
        "người tham khảo",
        "người xác nhận",
        "thông tin tham chiếu",
        "tham chiếu",
    }  # fmt: skip
)

# Tiêu đề mục CV thông dụng: gặp một trong các tiêu đề này thì mục người tham chiếu kết thúc.
CV_SECTION_HEADINGS_FOLDED: Final[frozenset[str]] = frozenset(
    {
        "projects",
        "project",
        "personal projects",
        "academic projects",
        "dự án",
        "dự án cá nhân",
        "skills",
        "technical skills",
        "kỹ năng",
        "kĩ năng",
        "experience",
        "work experience",
        "kinh nghiệm",
        "kinh nghiệm làm việc",
        "education",
        "học vấn",
        "certifications",
        "certificates",
        "chứng chỉ",
        "awards",
        "giải thưởng",
        "activities",
        "hoạt động",
        "hoạt động ngoại khóa",
        "hoạt động ngoại khoá",
        "languages",
        "ngoại ngữ",
        "interests",
        "sở thích",
        "publications",
        "summary",
        "objective",
        "mục tiêu",
        "mục tiêu nghề nghiệp",
        "about me",
        "giới thiệu bản thân",
    }  # fmt: skip
)
