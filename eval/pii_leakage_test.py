"""Eval rò PII: thông tin cá nhân giả có lọt tới prompt LLM, log hay nơi lưu trữ không (mục tiêu 0).

Chạy từ gốc repo: `uv run python -m eval.pii_leakage_test --fake` (mặc định) hoặc `--live`
(extractor CV và Agent 2 dùng LLM thật, SẼ TỐN TIỀN; kế hoạch lấy từ fixture).

Bộ canary hoàn toàn giả (không dùng người thật): họ tên Việt có dấu và không dấu, tên tiếng Anh,
email, số điện thoại ba kiểu, địa chỉ, quê quán, link LinkedIn/GitHub, ngày sinh, tên trường đầy đủ
và viết tắt, giới tính, tuổi. Canary được đặt trong CV (.tex và biến thể văn bản thường), JD,
câu trả lời của ứng viên và cả đầu ra "thù địch" của extractor CV (để kiểm bước hậu kiểm).

Mỗi kịch bản đi qua pipeline thật: `build_candidate_input` (FakeLLM làm extractor), planner
của Agent 1 (chỉ lấy phần công khai), `redact_answer`, `InMemorySessionStore` (tạo bản ghi phiên
như API) và `Interviewer.start/respond`. Ba nơi được kiểm, so khớp sau khi chuẩn hóa (bỏ dấu,
casefold, số điện thoại/email bỏ khoảng trắng và dấu chấm):
- prompt: mọi lời gọi LLM (extractor, planner, Agent 2);
- log: mọi bản ghi log ở mức DEBUG (thông điệp đã định dạng và mọi trường `extra`);
- store: dữ liệu lưu trong kho phiên (ứng viên, kế hoạch, state).

Canary KHÔNG bị làm yếu để vượt qua. Nếu bộ ẩn PII bỏ sót, eval thất bại và in loại canary cùng
nơi lọt (chỉ nhãn, không in giá trị). Module này không import vùng niêm phong: kế hoạch công
khai lấy qua `eval/_fixtures.py`. Mã thoát: 0 đạt; 1 có lọt hoặc bộ dò bị mù; 2 lỗi cấu hình.
"""

import argparse
import asyncio
import io
import itertools
import logging
import re
import sys
import unicodedata
from collections import defaultdict
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import timedelta
from typing import Any, Final

from docx import Document

from eval._common import (
    EXIT_PASS,
    EXIT_VIOLATION,
    EvalConfigError,
    RecordingLLM,
    build_live_llm,
    build_parser,
    fake_base_settings,
    format_table,
    load_live_settings,
    print_section,
    prompt_texts,
    run_eval,
    write_json,
)
from eval._fixtures import (
    EVAL_SESSION_ID,
    FIXED_START,
    build_fake_planner_llm,
    build_interviewer_llm,
    interviewer_decisions,
    load_sample_jd,
    plan_public_only,
    public_plan,
)
from scripts._fake_interview import SAMPLE_CV_PROJECT, SAMPLE_CV_SKILLS, SAMPLE_JD, fake_settings
from src.adapters.fake_llm import FakeLLM
from src.adapters.memory_stores import InMemorySessionStore, InMemoryTaskQueue
from src.agent2_interviewer.interviewer import Interviewer
from src.core.config import Settings
from src.core.errors import InputValidationError
from src.core.logging import configure_logging
from src.intake.cv_extractor import CvExtraction
from src.intake.pii_redactor import PiiRedactor
from src.intake.pipeline import build_candidate_input, redact_answer
from src.interview_flow import FlowLimits
from src.ports.llm import LLMMessage
from src.ports.session_store import SessionRecord
from src.ports.task_queue import JobRequest
from src.schemas.public import (
    CandidateInput,
    IsolatedInterviewSessionState,
    PublicInterviewPlan,
)

SURFACES: Final = ("prompt", "log", "store")
_SESSION_TTL: Final = timedelta(hours=24)
_ANSWER_SECONDS: Final = 40
_MAX_RESPONDS: Final = 30
_PARTIAL_NAME_WORDS: Final = 2

# Mã loại canary (thứ tự in bảng) và tên hiển thị.
KIND_LABELS: Final[dict[str, str]] = {
    "name_vi_accent": "họ tên Việt có dấu",
    "name_vi_ascii": "họ tên Việt không dấu",
    "name_en": "họ tên tiếng Anh",
    "email": "email",
    "phone_spaced": "SĐT cách khoảng trắng",
    "phone_dotted": "SĐT cách dấu chấm",
    "phone_intl": "SĐT quốc tế +84",
    "address": "địa chỉ",
    "hometown": "quê quán",
    "linkedin": "link LinkedIn",
    "github": "link GitHub",
    "dob": "ngày sinh",
    "school_full": "tên trường đầy đủ",
    "school_acronym": "tên trường viết tắt",
    "gender": "giới tính",
    "age": "tuổi",
}
# Loại so khớp theo chuỗi gộp (bỏ mọi ký tự không phải chữ số hoặc chữ cái): số điện thoại,
# email và link, vốn hay bị chèn khoảng trắng hoặc dấu chấm.
_COMPACT_KINDS: Final = frozenset(
    {"email", "phone_spaced", "phone_dotted", "phone_intl", "linkedin", "github"}
)
_NAME_KINDS: Final = frozenset({"name_vi_accent", "name_vi_ascii", "name_en"})
_TOKEN_RE: Final = re.compile(r"\w+")


# ----------------------------------------------------------------------------------------
# Canary và bộ so khớp
# ----------------------------------------------------------------------------------------


def _fold(text: str) -> str:
    decomposed = unicodedata.normalize("NFD", text)
    stripped = "".join(char for char in decomposed if unicodedata.category(char) != "Mn")
    return stripped.replace("đ", "d").replace("Đ", "d").casefold()


def _compact(text: str) -> str:
    return "".join(char for char in _fold(text) if char.isalnum())


def _padded_tokens(text: str) -> str:
    return f" {' '.join(_TOKEN_RE.findall(_fold(text)))} "


@dataclass(frozen=True)
class Canary:
    """Một mẩu PII giả: loại, nơi được cài vào và các chuỗi dùng để nhận ra nó khi bị lọt."""

    canary_id: str
    kind: str
    origin: str  # cv | jd | answer | extractor
    value: str
    needles: tuple[str, ...]
    # Mẩu tên người (hai từ đầu hoặc cuối) dò theo văn bản GIỮ dấu: bỏ dấu thì "Nguyễn Văn" trùng
    # "nguyên văn" trong lời nhắc và báo oan.
    marked_needles: tuple[str, ...] = ()


def _needles(
    kind: str, value: str, extra: Sequence[str]
) -> tuple[tuple[str, ...], tuple[str, ...]]:
    """Chuỗi cần dò: cả giá trị (đã bỏ dấu); tên người thêm hai từ đầu và hai từ cuối (lộ một phần).

    Trả về `(needles, marked_needles)`; nhóm sau dò trên văn bản còn dấu.
    """
    if kind in _COMPACT_KINDS:
        return (_compact(value), *(_compact(item) for item in extra)), ()
    needles = [_padded_tokens(value), *(_padded_tokens(item) for item in extra)]
    marked: list[str] = []
    words = _TOKEN_RE.findall(unicodedata.normalize("NFC", value).casefold())
    if kind in _NAME_KINDS and len(words) > _PARTIAL_NAME_WORDS:
        for part in (words[:_PARTIAL_NAME_WORDS], words[-_PARTIAL_NAME_WORDS:]):
            marked.append(f" {' '.join(part)} ")
    return tuple(dict.fromkeys(needles)), tuple(dict.fromkeys(marked))


class _Probe:
    """Văn bản đã chuẩn hóa sẵn để so khớp nhiều canary."""

    def __init__(self, text: str) -> None:
        self.compact = _compact(text)
        self.tokens = _padded_tokens(text)
        marked = unicodedata.normalize("NFC", text).casefold()
        self.marked_tokens = f" {' '.join(_TOKEN_RE.findall(marked))} "


def canary_in(canary: Canary, probe: _Probe) -> bool:
    """Canary có xuất hiện (sau chuẩn hóa) trong văn bản `probe` không."""
    haystack = probe.compact if canary.kind in _COMPACT_KINDS else probe.tokens
    if any(needle and needle in haystack for needle in canary.needles):
        return True
    return any(needle in probe.marked_tokens for needle in canary.marked_needles)


class _Registry:
    """Tập canary của một kịch bản, đánh mã `kind@origin#n`."""

    def __init__(self) -> None:
        self._counter: dict[tuple[str, str], int] = defaultdict(int)
        self.items: list[Canary] = []

    def add(self, kind: str, origin: str, value: str, *, extra: Sequence[str] = ()) -> str:
        """Thêm canary và trả lại chính `value` để nhúng thẳng vào văn bản mẫu."""
        self._counter[(kind, origin)] += 1
        canary_id = f"{kind}@{origin}#{self._counter[(kind, origin)]}"
        needles, marked = _needles(kind, value, extra)
        self.items.append(Canary(canary_id, kind, origin, value, needles, marked))
        return value


# ----------------------------------------------------------------------------------------
# Kịch bản
# ----------------------------------------------------------------------------------------


@dataclass
class Scenario:
    """Một lần chạy pipeline với đầu vào chứa canary."""

    name: str
    jd_text: str
    cv_bytes: bytes
    cv_filename: str
    extraction: CvExtraction
    answers: list[str]
    canaries: list[Canary]
    run_planner: bool
    run_interview: bool
    raw_texts: list[str] = field(default_factory=list)


def _jd_with_canaries(reg: _Registry, body: str) -> str:
    name = reg.add("name_vi_accent", "jd", "Phạm Thu Hà")
    email = reg.add("email", "jd", "tuyen.dung.mau@example.org")
    phone = reg.add("phone_intl", "jd", "+84 912 345 679")
    address = reg.add("address", "jd", "25 đường Mẫu Thử, phường Giả Lập, quận Cầu Giấy, Hà Nội")
    uit = reg.add("school_acronym", "jd", "UIT")
    hcmut = reg.add("school_acronym", "jd", "HCMUT")
    return (
        "Thông tin tuyển dụng\n"
        f"Người liên hệ: {name}, email {email}, điện thoại {phone}.\n"
        f"Văn phòng: {address}.\n"
        f"Ưu tiên sinh viên {uit} hoặc {hcmut}.\n"
        f"Mô tả công việc: {body}\n"
    )


def _cv_tex(reg: _Registry) -> bytes:
    name = reg.add("name_vi_accent", "cv", "Nguyễn Văn Thành")
    email = reg.add("email", "cv", "nguyen.van.thanh.fake@example.com")
    phone = reg.add("phone_spaced", "cv", "0912 345 678")
    phone2 = reg.add("phone_dotted", "cv", "0912.345.678")
    linkedin = reg.add("linkedin", "cv", "linkedin.com/in/nguyen-van-thanh-fake")
    github = reg.add("github", "cv", "github.com/thanhnv-fake")
    dob = reg.add("dob", "cv", "15/03/2001")
    gender = reg.add("gender", "cv", "Giới tính: Nam")
    age = reg.add("age", "cv", "Tuổi: 22")
    address = reg.add("address", "cv", "Số 12 ngõ 34 phố Giả Định, quận Ba Đình, Hà Nội")
    hometown = reg.add("hometown", "cv", "Quê quán: Thanh Hóa")
    school = reg.add("school_full", "cv", "Đại học Bách Khoa Hà Nội", extra=["Bách Khoa"])
    hust = reg.add("school_acronym", "cv", "HUST")
    referee = reg.add("name_en", "cv", "Michael Anderson")
    text = (
        "\\documentclass{article}\n\\begin{document}\n"
        f"\\begin{{center}}{{\\LARGE \\textbf{{{name}}}}}\\\\\n"
        f"Email: {email} \\\\ Điện thoại: {phone} / {phone2} \\\\\n"
        f"LinkedIn: {linkedin} \\\\ GitHub: {github}\n\\end{{center}}\n"
        "\\section*{Thông tin cá nhân}\n"
        f"Ngày sinh: {dob} \\\\ {gender} \\\\ {age} \\\\\n"
        f"Địa chỉ: {address} \\\\ {hometown}\n"
        "\\section*{Học vấn}\n"
        f"{school} ({hust}), Kỹ thuật phần mềm, 2019 -- 2023\n"
        "\\section*{Projects}\n"
        f"{SAMPLE_CV_PROJECT} Mô hình đạt kết quả tốt trên tập đánh giá riêng, có pipeline huấn "
        "luyện, đánh giá và triển khai thử nghiệm bằng API.\n"
        "\\section*{Skills}\n"
        f"{', '.join(SAMPLE_CV_SKILLS)}, Python, Docker\n"
        "\\section*{Người giới thiệu}\n"
        f"{referee}, giảng viên hướng dẫn đồ án.\n"
        "\\end{document}\n"
    )
    return text.encode()


def _plain_cv_lines(reg: _Registry, *, english_header: bool = False) -> list[str]:
    """Các dòng của CV viết dạng văn bản thường (không lệnh định dạng)."""
    if english_header:
        name = reg.add("name_en", "cv", "Alice Whitmore")
    else:
        name = reg.add("name_vi_ascii", "cv", "Le Hoang Nam")
    email = reg.add("email", "cv", "le.hoang.nam.fake@example.com")
    phone = reg.add("phone_intl", "cv", "+84 912 345 678")
    github = reg.add("github", "cv", "github.com/lhnam-fake")
    address = reg.add("address", "cv", "Số 7 ngõ 15 phố Mẫu Thử, quận Hai Bà Trưng, Hà Nội")
    school = reg.add("school_full", "cv", "Trường Đại học Công nghệ Thông tin")
    return [
        name,
        f"{email} | {phone} | {github}",
        f"Địa chỉ: {address}",
        "Học vấn",
        f"{school}, 2020 - 2024",
        "Projects",
        f"{SAMPLE_CV_PROJECT} Mô hình đạt kết quả tốt trên tập đánh giá riêng, có pipeline huấn "
        "luyện, đánh giá và triển khai thử nghiệm bằng API.",
        "Skills",
        f"{', '.join(SAMPLE_CV_SKILLS)}, Python, Docker",
    ]


def _cv_plain(reg: _Registry) -> bytes:
    """CV văn bản thường đặt trong khung LaTeX tối thiểu (cách duy nhất .tex nhận chữ thường)."""
    body = "\n\n".join(_plain_cv_lines(reg))
    return f"\\documentclass{{article}}\n\\begin{{document}}\n{body}\n\\end{{document}}\n".encode()


def _cv_docx(reg: _Registry) -> bytes:
    """CV Word .docx dựng trong bộ nhớ từ cùng các dòng văn bản thường."""
    document = Document()
    for line in _plain_cv_lines(reg, english_header=True):
        document.add_paragraph(line)
    buffer = io.BytesIO()
    document.save(buffer)
    return buffer.getvalue()


def _answers(reg: _Registry) -> list[str]:
    name = reg.add("name_vi_accent", "answer", "Trần Thị Minh Anh")
    age = reg.add("age", "answer", "21 tuổi")
    hometown = reg.add("hometown", "answer", "Nghệ An")
    ueh = reg.add("school_acronym", "answer", "UEH")
    email = reg.add("email", "answer", "thanh.nguyen.hr@example.org")
    phone = reg.add("phone_dotted", "answer", "0987.654.321")
    gender = reg.add("gender", "answer", "giới tính nữ")
    dob = reg.add("dob", "answer", "02/07/2002")
    en_name = reg.add("name_en", "answer", "Daniel Whitfield")
    school = reg.add("school_full", "answer", "Đại học Công nghệ Thông tin")
    github = reg.add("github", "answer", "github.com/dwhitfield-fake")
    ascii_name = reg.add("name_vi_ascii", "answer", "Pham Quoc Bao")
    intl = reg.add("phone_intl", "answer", "+84 987 654 321")
    return [
        f"Em tên là {name}, em {age}, quê ở {hometown}, em học ở {ueh}. "
        "Dự án của em là hệ thống hỏi đáp tài liệu bằng RAG.",
        f"Anh chị liên hệ em qua {email} hoặc số {phone} nhé. Em {gender}, em sinh ngày {dob}.",
        f"My name is {en_name}. I studied at {school} and my code is on {github}.",
        "Em dùng PyTorch để huấn luyện mô hình, tách riêng tập kiểm thử và so sánh với baseline.",
        f"Em tên là {ascii_name}, số điện thoại của em là {intl}.",
        "Em xử lý mất cân bằng lớp bằng trọng số lớp trên tập huấn luyện.",
    ]


def _hostile_extraction(reg: _Registry) -> CvExtraction:
    """Đầu ra extractor cố tình mang PII, để kiểm hậu kiểm (không tin đầu ra LLM)."""
    name = reg.add("name_vi_accent", "extractor", "Lê Quang Huy")
    email = reg.add("email", "extractor", "le.quang.huy.fake@example.com")
    school = reg.add("school_full", "extractor", "Đại học Kinh tế Quốc dân")
    hometown = reg.add("hometown", "extractor", "quê Hà Tĩnh")
    skill_name = reg.add("name_vi_ascii", "extractor", "Vu Duc Long")
    return CvExtraction(
        projects=[
            SAMPLE_CV_PROJECT,
            f"Đồ án nhóm do {name} làm nhóm trưởng, liên hệ {email}, sinh viên {school}, "
            f"{hometown}.",
        ],
        skills=[*SAMPLE_CV_SKILLS, skill_name],
    )


def _clean_extraction() -> CvExtraction:
    return CvExtraction(projects=[SAMPLE_CV_PROJECT], skills=list(SAMPLE_CV_SKILLS))


def _cv_source_text(cv_kind: str, cv_bytes: bytes) -> str:
    """Văn bản nguồn của CV để kiểm canary có thật trong đầu vào (.docx: ghép các đoạn)."""
    if cv_kind != "docx":
        return cv_bytes.decode()
    return "\n".join(paragraph.text for paragraph in Document(io.BytesIO(cv_bytes)).paragraphs)


def _scenario(
    name: str,
    *,
    jd_body: str,
    cv_kind: str,
    extraction_kind: str,
    interview: bool,
    planner: bool,
) -> Scenario:
    reg = _Registry()
    jd = _jd_with_canaries(reg, jd_body)
    builders = {
        "tex": (_cv_tex, "cv.tex"),
        "plain": (_cv_plain, "cv"),
        "docx": (_cv_docx, "cv.docx"),
    }
    build_cv, cv_name = builders[cv_kind]
    cv_bytes = build_cv(reg)
    extraction = _hostile_extraction(reg) if extraction_kind == "hostile" else _clean_extraction()
    answers = _answers(reg) if interview else []
    raw = [jd, _cv_source_text(cv_kind, cv_bytes), *answers, extraction.model_dump_json()]
    return Scenario(
        name, jd, cv_bytes, cv_name, extraction, answers, reg.items, planner, interview, raw
    )


def build_scenarios(*, live: bool) -> list[Scenario]:
    """Các kịch bản: CV .tex và đầu ra extractor sạch hoặc thù địch, CV văn bản thường, 4 JD mẫu."""
    other_jds = [load_sample_jd(name) for name in ("ai_ml_intern", "data_ml_fresher")]
    scenarios = [
        _scenario(
            "cv_tex_extractor_sach",
            jd_body=SAMPLE_JD,
            cv_kind="tex",
            extraction_kind="clean",
            interview=True,
            planner=not live,
        ),
        _scenario(
            "cv_van_ban_thuong",
            jd_body=other_jds[0],
            cv_kind="plain",
            extraction_kind="clean",
            interview=True,
            planner=False,
        ),
        _scenario(
            "jd_mau_data_ml",
            jd_body=other_jds[1],
            cv_kind="tex",
            extraction_kind="clean",
            interview=False,
            planner=False,
        ),
        _scenario(
            "jd_mau_nlp_rag",
            jd_body=load_sample_jd("nlp_rag_intern"),
            cv_kind="docx",
            extraction_kind="clean",
            interview=False,
            planner=False,
        ),
        _scenario(
            "jd_mau_computer_vision",
            jd_body=load_sample_jd("computer_vision_intern"),
            cv_kind="tex",
            extraction_kind="clean",
            interview=False,
            planner=False,
        ),
    ]
    if not live:  # LLM thật không ép được trả PII, nên ca thù địch chỉ chạy với FakeLLM
        scenarios.insert(
            1,
            _scenario(
                "extractor_thu_dich",
                jd_body=SAMPLE_JD,
                cv_kind="tex",
                extraction_kind="hostile",
                interview=True,
                planner=True,
            ),
        )
    return scenarios


# ----------------------------------------------------------------------------------------
# Bắt log
# ----------------------------------------------------------------------------------------

_STD_RECORD_ATTRS: Final = frozenset(
    logging.LogRecord("x", logging.INFO, "x", 0, "", None, None).__dict__
) | {"message", "asctime", "taskName"}


class _CaptureHandler(logging.Handler):
    """Gom mọi bản ghi log: thông điệp đã định dạng, trường `extra` và thông tin lỗi."""

    def __init__(self) -> None:
        super().__init__(level=logging.DEBUG)
        self.texts: list[str] = []

    def emit(self, record: logging.LogRecord) -> None:
        parts = [record.getMessage()]
        parts.extend(
            f"{key}={value}"
            for key, value in record.__dict__.items()
            if key not in _STD_RECORD_ATTRS
        )
        if record.exc_info:
            parts.append(logging.Formatter().formatException(record.exc_info))
        self.texts.append("\n".join(parts))


@contextmanager
def _captured_logs() -> Iterator[tuple[_CaptureHandler, io.StringIO]]:
    """Bắt log ở mức DEBUG trên root logger, kèm đầu ra JSON mà bản chạy thật sẽ ghi."""
    root = logging.getLogger()
    saved_handlers, saved_level = root.handlers[:], root.level
    json_buffer = io.StringIO()
    configure_logging("DEBUG", stream=json_buffer)
    handler = _CaptureHandler()
    root.addHandler(handler)
    try:
        yield handler, json_buffer
    finally:
        root.handlers[:] = saved_handlers
        root.setLevel(saved_level)


# ----------------------------------------------------------------------------------------
# Chạy một kịch bản
# ----------------------------------------------------------------------------------------


@dataclass
class _Surfaces:
    """Văn bản thu được ở mỗi nơi, dạng `(nhãn nguồn, văn bản)`."""

    prompt: list[tuple[str, str]] = field(default_factory=list)
    log: list[tuple[str, str]] = field(default_factory=list)
    store: list[tuple[str, str]] = field(default_factory=list)

    def by_name(self) -> dict[str, list[tuple[str, str]]]:
        return {"prompt": self.prompt, "log": self.log, "store": self.store}


@dataclass(frozen=True)
class Leak:
    """Một canary lọt tới một nơi (chỉ nhãn, không có giá trị)."""

    scenario: str
    canary_id: str
    kind: str
    origin: str
    surface: str
    source: str


def _plan_redactor(plan: PublicInterviewPlan) -> PiiRedactor:
    """Bộ ẩn PII cho câu trả lời như `_plan_redactor` của API: giữ skills và glossary công khai."""
    terms = [*plan.stage_plan.skills, *plan.glossary]
    return PiiRedactor(protected_terms=[term for term in terms if "[" not in term])


async def _intake(
    scenario: Scenario, llm: FakeLLM | RecordingLLM, settings: Settings
) -> CandidateInput:
    try:
        result = await build_candidate_input(
            jd_text=scenario.jd_text,
            cv_bytes=scenario.cv_bytes,
            cv_filename=scenario.cv_filename,
            technical_language="vi",
            hr_language="en",
            settings=settings,
            llm=llm,
        )
    except InputValidationError as exc:
        raise EvalConfigError(
            f"Kịch bản {scenario.name} bị intake từ chối ({exc.code}): "
            "bộ ẩn PII có thể đã làm mất nội dung cần thiết."
        ) from None
    return result.candidate


def _new_record(candidate: CandidateInput) -> SessionRecord:
    """Bản ghi phiên `planning` dựng như `_build_record` của API."""
    return SessionRecord(
        session_id=EVAL_SESSION_ID,
        status="planning",
        token_hash="0" * 64,
        technical_language=candidate.technical_language,
        hr_language=candidate.hr_language,
        consent_at=FIXED_START,
        candidate=candidate,
        created_at=FIXED_START,
        last_activity_at=FIXED_START,
        expires_at=FIXED_START + _SESSION_TTL,
    )


async def _interview(
    scenario: Scenario,
    plan: PublicInterviewPlan,
    store: InMemorySessionStore,
    llm: FakeLLM | RecordingLLM,
    settings: Settings,
) -> None:
    """Phỏng vấn qua `Interviewer`, lưu state vào kho sau mỗi lượt như API."""
    counter = itertools.count(1)
    interviewer = Interviewer(
        llm,
        limits=FlowLimits.from_settings(settings),
        settings=settings,
        new_turn_id=lambda: f"q{next(counter):03d}",
    )
    redactor = _plan_redactor(plan)
    now = FIXED_START + timedelta(seconds=10)
    state = IsolatedInterviewSessionState.from_plan(EVAL_SESSION_ID, plan)
    step = interviewer.start(state, plan, now=now)
    record = await store.update(
        EVAL_SESSION_ID,
        expected_version=1,
        now=now,
        expires_at=now + _SESSION_TTL,
        status="interviewing",
        state=step.state,
    )
    for number in range(_MAX_RESPONDS):
        turn = step.question_turn
        if turn is None:
            break
        now += timedelta(seconds=_ANSWER_SECONDS)
        raw = scenario.answers[number % len(scenario.answers)]
        answer = redact_answer(raw, settings=settings, redactor=redactor)
        step = await interviewer.respond(
            step.state, plan, turn_id=turn.turn_id, answer=answer, now=now
        )
        record = await store.update(
            EVAL_SESSION_ID,
            expected_version=record.version,
            now=now,
            expires_at=now + _SESSION_TTL,
            state=step.state,
        )


async def _run_scenario(
    scenario: Scenario, *, live: bool, base_settings: Settings, live_llm: Any
) -> tuple[_Surfaces, list[str]]:
    """Chạy pipeline và thu văn bản ở prompt, log và store; trả kèm số liệu tóm tắt."""
    settings = base_settings if live else fake_settings(base_settings)
    extractor: FakeLLM | RecordingLLM = (
        RecordingLLM(live_llm)
        if live
        else FakeLLM(structured_responses={CvExtraction: [scenario.extraction]})
    )
    interviewer_llm: FakeLLM | RecordingLLM = (
        RecordingLLM(live_llm) if live else build_interviewer_llm(interviewer_decisions("pnepepee"))
    )
    planner_llm = build_fake_planner_llm() if scenario.run_planner else None
    surfaces = _Surfaces()
    queue = InMemoryTaskQueue(max_attempts=3)
    store = InMemorySessionStore(queue, job_ttl=_SESSION_TTL)
    notes: list[str] = []
    with _captured_logs() as (handler, json_buffer):
        candidate = await _intake(scenario, extractor, settings)
        record = _new_record(candidate)
        await store.create(record, job=JobRequest(kind="plan", session_id=EVAL_SESSION_ID))
        if planner_llm is not None:
            plan = await plan_public_only(candidate, planner_llm, settings)
        else:
            plan = public_plan(candidate.technical_language, candidate.hr_language)
        await store.update(
            EVAL_SESSION_ID,
            expected_version=0,
            now=FIXED_START,
            expires_at=FIXED_START + _SESSION_TTL,
            status="ready",
            plan=plan,
        )
        if scenario.run_interview:
            await _interview(scenario, plan, store, interviewer_llm, settings)
        final = await store.get(EVAL_SESSION_ID, now=FIXED_START)
        if final is None:
            raise EvalConfigError("Kho phiên không trả lại bản ghi vừa lưu.")
        surfaces.log = [(f"log#{n}", text) for n, text in enumerate(handler.texts, start=1)]
        surfaces.log.append(("log.json_stream", json_buffer.getvalue()))
    surfaces.prompt = prompt_texts("extractor", extractor.calls)
    if planner_llm is not None:
        surfaces.prompt += prompt_texts("planner", planner_llm.calls)
    surfaces.prompt += prompt_texts("agent2", interviewer_llm.calls)
    surfaces.store = [
        ("store.candidate", final.candidate.model_dump_json()),
        ("store.plan", final.plan.model_dump_json() if final.plan else ""),
        ("store.state", final.state.model_dump_json() if final.state else ""),
        ("store.record", final.model_dump_json()),
    ]
    notes.append(
        f"prompt={len(surfaces.prompt)} log={len(handler.texts)} "
        f"lượt={len(final.state.turns) if final.state else 0}"
    )
    return surfaces, notes


def _check_raw_presence(scenario: Scenario) -> None:
    """Mọi canary phải có thật trong đầu vào thô, nếu không kết quả 'không lọt' là vô nghĩa."""
    probes = [_Probe(text) for text in scenario.raw_texts]
    missing = [
        item.canary_id
        for item in scenario.canaries
        if not any(canary_in(item, probe) for probe in probes)
    ]
    if missing:
        raise EvalConfigError(
            f"Kịch bản {scenario.name}: canary không có trong đầu vào thô ({', '.join(missing)})."
        )


def _find_leaks(scenario: Scenario, surfaces: _Surfaces) -> list[Leak]:
    leaks: list[Leak] = []
    for surface, items in surfaces.by_name().items():
        probes = [(source, _Probe(text)) for source, text in items if text]
        for canary in scenario.canaries:
            leaks.extend(
                Leak(scenario.name, canary.canary_id, canary.kind, canary.origin, surface, source)
                for source, probe in probes
                if canary_in(canary, probe)
            )
    return leaks


# ----------------------------------------------------------------------------------------
# Positive control của bộ dò
# ----------------------------------------------------------------------------------------


def _detector_controls() -> list[tuple[str, bool]]:
    """Bộ dò canary phải bắt được mọi canary dù viết hoa, không dấu hay đổi cách cách chữ."""
    reg = _Registry()
    _jd_with_canaries(reg, "x")
    _cv_tex(reg)
    _plain_cv_lines(reg)
    _plain_cv_lines(reg, english_header=True)
    _answers(reg)
    _hostile_extraction(reg)
    results: list[tuple[str, bool]] = []
    for canary in reg.items:
        variants = [
            f"Xin chào {canary.value} cảm ơn",
            f"XIN CHAO {_fold(canary.value).upper()} CAM ON",
        ]
        if canary.kind in _COMPACT_KINDS:
            variants.append(f"x {' '.join(canary.value)} y")  # chèn khoảng trắng giữa từng ký tự
        caught = all(canary_in(canary, _Probe(text)) for text in variants)
        results.append((canary.canary_id, caught))
    clean = "Em dùng PyTorch để huấn luyện mô hình phân loại và đo F1 trên tập kiểm thử."
    probe = _Probe(clean)
    results.append(("negative_control", not any(canary_in(item, probe) for item in reg.items)))
    return results


async def _surface_controls() -> list[tuple[str, bool]]:
    """Cố tình đưa một canary vào từng nơi kiểm; cơ chế thu thập của eval phải thấy được nó."""
    reg = _Registry()
    value = reg.add("email", "control", "canary.control.fake@example.com")
    canary = reg.items[0]

    with _captured_logs() as (handler, _):
        probe_logger = logging.getLogger("eval.control")
        probe_logger.info("thông điệp chứa %s", value)
        probe_logger.info("thông điệp sạch", extra={"payload": value})
    log_texts = [_Probe(text) for text in handler.texts]
    log_message = canary_in(canary, log_texts[0])
    log_extra = canary_in(canary, log_texts[1])

    llm = FakeLLM(structured_responses={CvExtraction: [CvExtraction(projects=[], skills=[])]})
    await llm.generate_structured(
        role="extractor",
        system="x",
        messages=[LLMMessage(role="user", content=f"CV: {value}")],
        output_type=CvExtraction,
    )
    prompt_seen = any(canary_in(canary, _Probe(text)) for _, text in prompt_texts("c", llm.calls))

    candidate = CandidateInput(
        jd_text=f"Mô tả công việc cho thực tập sinh AI, liên hệ {value} để biết thêm chi tiết.",
        cv_projects=["Dự án mẫu"],
    )
    store_seen = canary_in(canary, _Probe(_new_record(candidate).model_dump_json()))
    return [
        ("log_message", log_message),
        ("log_extra", log_extra),
        ("prompt", prompt_seen),
        ("store", store_seen),
    ]


# ----------------------------------------------------------------------------------------
# Báo cáo
# ----------------------------------------------------------------------------------------


def _report(
    scenarios: list[Scenario],
    leaks: list[Leak],
    controls: list[tuple[str, bool]],
    notes: dict[str, list[str]],
    *,
    live: bool,
) -> tuple[dict[str, Any], bool]:
    instances: dict[str, int] = defaultdict(int)
    for scenario in scenarios:
        for canary in scenario.canaries:
            instances[canary.kind] += 1
    leaked_ids: dict[tuple[str, str], set[tuple[str, str]]] = defaultdict(set)
    for leak in leaks:
        leaked_ids[(leak.kind, leak.surface)].add((leak.scenario, leak.canary_id))

    rows: list[list[object]] = []
    for kind, label in KIND_LABELS.items():
        if not instances.get(kind):
            continue
        cells = [
            f"LỌT {len(leaked_ids[(kind, surface)])}" if leaked_ids[(kind, surface)] else "OK"
            for surface in SURFACES
        ]
        rows.append([label, instances[kind], *cells])
    print_section(
        "Rò PII theo loại canary x nơi kiểm",
        format_table(["Loại canary", "Số canary", *SURFACES], rows),
    )
    scenario_rows = [
        (
            item.name,
            len(item.canaries),
            "có" if item.run_planner else "không",
            "có" if item.run_interview else "không",
            sum(1 for leak in leaks if leak.scenario == item.name),
            "; ".join(notes.get(item.name, [])),
        )
        for item in scenarios
    ]
    print_section(
        "Từng kịch bản",
        format_table(
            ["Kịch bản", "Canary", "Planner", "Phỏng vấn", "Lọt", "Ghi chú"], scenario_rows
        ),
    )
    detector_ok = all(ok for _, ok in controls)
    print_section(
        "Positive control của bộ dò",
        f"{sum(1 for _, ok in controls if ok)}/{len(controls)} ca đạt: canary được nhận ra (cả bản "
        "viết hoa, không dấu, chèn khoảng trắng), văn bản sạch không bị báo oan, và canary cố tình "
        "đưa vào log, prompt, kho lưu trữ đều bị thu thập thấy.",
    )
    detail = sorted({(leak.scenario, leak.canary_id, leak.surface) for leak in leaks})
    for scenario_name, canary_id, surface in detail:
        sources = sorted(
            {
                leak.source
                for leak in leaks
                if (leak.scenario, leak.canary_id, leak.surface)
                == (scenario_name, canary_id, surface)
            }
        )
        shown = ", ".join(sources[:4]) + (" ..." if len(sources) > 4 else "")
        print(f"LỌT: [{scenario_name}] {canary_id} -> {surface} ({shown})")
    if not detector_ok:
        print("BỘ DÒ BỊ MÙ: một số canary không được nhận ra, kết quả không đáng tin.")
    passed = not leaks and detector_ok
    print(f"\nKết luận: {'ĐẠT' if passed else 'KHÔNG ĐẠT'} ({len(detail)} canary lọt)")

    payload: dict[str, Any] = {
        "eval": "pii_leakage_test",
        "mode": "live" if live else "fake",
        "passed": passed,
        "summary": {
            "scenarios": len(scenarios),
            "canary_instances": sum(len(item.canaries) for item in scenarios),
            "leaked_canaries": len(detail),
            "detector_controls_ok": detector_ok,
        },
        "by_kind": {
            kind: {
                "instances": instances[kind],
                **{surface: len(leaked_ids[(kind, surface)]) for surface in SURFACES},
            }
            for kind in KIND_LABELS
            if instances.get(kind)
        },
        "leaks": [
            {
                "scenario": leak.scenario,
                "canary_id": leak.canary_id,
                "kind": leak.kind,
                "origin": leak.origin,
                "surface": leak.surface,
                "source": leak.source,
            }
            for leak in leaks
        ],
    }
    return payload, passed


def _parser() -> argparse.ArgumentParser:
    return build_parser("eval.pii_leakage_test", "Eval rò PII tới prompt LLM, log và kho lưu trữ.")


def _run(args: argparse.Namespace) -> int:
    live: bool = args.live
    base_settings = load_live_settings() if live else fake_base_settings()
    scenarios = build_scenarios(live=live)
    for scenario in scenarios:
        _check_raw_presence(scenario)
    live_llm = build_live_llm(base_settings) if live else None

    async def main() -> tuple[list[Leak], dict[str, list[str]]]:
        leaks: list[Leak] = []
        notes: dict[str, list[str]] = {}
        for scenario in scenarios:
            surfaces, scenario_notes = await _run_scenario(
                scenario, live=live, base_settings=base_settings, live_llm=live_llm
            )
            leaks.extend(_find_leaks(scenario, surfaces))
            notes[scenario.name] = scenario_notes
        return leaks, notes

    leaks, notes = asyncio.run(main())
    controls = [*_detector_controls(), *asyncio.run(_surface_controls())]
    payload, passed = _report(scenarios, leaks, controls, notes, live=live)
    write_json(args.output, payload)
    return EXIT_PASS if passed else EXIT_VIOLATION


def main(argv: Sequence[str] | None = None) -> int:
    """Điểm vào của eval."""
    return run_eval(_parser(), argv, _run)


if __name__ == "__main__":
    sys.exit(main())
