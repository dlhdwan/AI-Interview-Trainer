"""CLI chạy trọn một buổi phỏng vấn trong terminal: lập kế hoạch, phỏng vấn, chấm điểm, báo cáo.

Chạy từ gốc repo: `uv run python -m scripts.run_interview --jd jd.txt --pitch pitch.txt` (dùng
Gemini thật theo `.env`), hoặc `uv run python -m scripts.run_interview --fake` (dữ liệu mẫu và
LLM giả, không cần khóa API, không gọi mạng).

Đây là công cụ dev chạy cả hai agent trong MỘT tiến trình (ngoại lệ có chủ đích so với kiến trúc
`api` / `worker`; không dùng trong `api`). Cô lập rubric vẫn giữ nguyên:
- rubric chỉ nằm trong biến cục bộ của `run_session`, không in, không ghi đĩa, không log;
- Agent 2 chỉ nhận `PublicInterviewPlan`;
- mọi đầu vào và câu trả lời đi qua `src/intake/` (kiểm tra và ẩn PII) trước khi tới LLM.

Stdout chỉ có hội thoại và báo cáo; log JSON và lỗi ra stderr. Trong buổi phỏng vấn: gõ câu trả
lời nhiều dòng, kết thúc bằng một dòng trống; `:audio <file>` trả lời bằng giọng nói; `:quit` dừng
sớm và chấm các lượt đã trả lời (chưa có lượt nào thì thoát, không chấm).

Mã thoát: 0 thành công; 2 lỗi đầu vào hoặc cấu hình; 1 lỗi nhà cung cấp, lỗi cô lập rubric hoặc
lỗi nghiệp vụ khác; 130 bị ngắt bằng Ctrl+C (không chấm). Lỗi chỉ in mã và thông điệp, không in
traceback. Lưu ý: dùng `-` (stdin) cho JD hoặc Pitch thì stdin đã cạn nên không gõ tiếp được câu
trả lời; chỉ hợp với đầu vào giả lập hoặc kết hợp `:audio`.
"""

import argparse
import asyncio
import logging
import sys
import uuid
from collections.abc import Callable, Iterator, Sequence
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path
from typing import Final, Literal, NoReturn, TextIO

from pydantic import BaseModel, ValidationError

from scripts._common import configure_utf8_output
from scripts._fake_interview import (
    SAMPLE_JD,
    SAMPLE_PITCH,
    SAMPLE_SKILLS,
    build_fake_llm,
    build_fake_stt,
    fake_settings,
)
from src.adapters.embedding_factory import build_embedding_client
from src.adapters.fake_embedding import FakeEmbeddingClient
from src.adapters.llm_factory import build_llm_client
from src.adapters.stt_factory import build_stt_client
from src.agent1_evaluator.evaluator import evaluate_session
from src.agent1_evaluator.planner import BankSearcher, build_interview_plan
from src.agent1_evaluator.retriever import BankRetriever, load_retriever
from src.agent2_interviewer.interviewer import Interviewer
from src.core.config import Settings, get_settings
from src.core.errors import AppError, ConfigurationError, InputValidationError
from src.core.logging import configure_logging
from src.intake.glossary import build_stt_glossary
from src.intake.pipeline import build_candidate_input, redact_answer
from src.intake.voice import transcribe_answer
from src.interview_flow import FlowLimits
from src.ports.llm import (
    LLMClient,
    LLMMessage,
    LLMRole,
    LLMStructuredResult,
    LLMTextResult,
    LLMUsage,
)
from src.ports.stt import SpeechToText
from src.schemas.public import (
    CandidateInput,
    InterviewTurn,
    IsolatedInterviewSessionState,
    Language,
    PublicInterviewPlan,
    Transcript,
)
from src.schemas.report import EvaluationReport

REPORT_SEPARATOR: Final = "===== BÁO CÁO ====="

EXIT_OK: Final = 0
EXIT_PROVIDER_ERROR: Final = 1
EXIT_INPUT_ERROR: Final = 2
EXIT_INTERRUPTED: Final = 130

_STDIN_MARK: Final = "-"
_PROMPT: Final = "> "
_CONTINUE_PROMPT: Final = "  "
_COMMAND_AUDIO: Final = ":audio"
_COMMAND_QUIT: Final = ":quit"

InputKind = Literal["answer", "command", "eof"]
InputFn = Callable[[str], str]


class _UsageError(Exception):
    """Tham số dòng lệnh sai (đã in thông báo ra stderr)."""


class _Parser(argparse.ArgumentParser):
    """ArgumentParser báo lỗi bằng ngoại lệ thay vì `sys.exit`, để `main` trả mã 2."""

    def error(self, message: str) -> NoReturn:
        self.print_usage(sys.stderr)
        print(f"{self.prog}: lỗi: {message}", file=sys.stderr)
        raise _UsageError


def _build_parser() -> argparse.ArgumentParser:
    parser = _Parser(prog="run_interview", description=__doc__.split("\n\n")[0])
    parser.add_argument("--jd", help="File JD (UTF-8) hoặc '-' để đọc từ stdin.")
    parser.add_argument("--pitch", help="File Project Pitch (UTF-8) hoặc '-' để đọc từ stdin.")
    parser.add_argument("--skills", type=Path, help="File Skills (UTF-8), tùy chọn.")
    parser.add_argument("--cv", type=Path, help="File CV dạng PDF có lớp chữ, tùy chọn.")
    parser.add_argument("--language", choices=["vi", "en"], help="Ngôn ngữ phần kỹ thuật.")
    parser.add_argument("--fake", action="store_true", help="Dữ liệu mẫu và LLM giả, không mạng.")
    parser.add_argument("--save-report", type=Path, help="Lưu báo cáo ra file .json (chưa có).")
    return parser


# ----------------------------------------------------------------------------------------
# Đếm token và log
# ----------------------------------------------------------------------------------------


class _CountingLLM:
    """Bọc một `LLMClient` để cộng dồn số lời gọi và token (chỉ số liệu, không giữ nội dung)."""

    def __init__(self, inner: LLMClient) -> None:
        self._inner = inner
        self.calls = 0
        self.input_tokens = 0
        self.output_tokens = 0

    @property
    def provider(self) -> str:
        """Tên provider của client được bọc."""
        return self._inner.provider

    def _add(self, usage: LLMUsage) -> None:
        self.calls += 1
        self.input_tokens += usage.input_tokens
        self.output_tokens += usage.output_tokens

    async def generate_text(
        self,
        *,
        role: LLMRole,
        system: str,
        messages: Sequence[LLMMessage],
        max_output_tokens: int | None = None,
    ) -> LLMTextResult:
        """Gọi client được bọc rồi cộng token."""
        result = await self._inner.generate_text(
            role=role, system=system, messages=messages, max_output_tokens=max_output_tokens
        )
        self._add(result.usage)
        return result

    async def generate_structured[T: BaseModel](
        self,
        *,
        role: LLMRole,
        system: str,
        messages: Sequence[LLMMessage],
        output_type: type[T],
        max_output_tokens: int | None = None,
    ) -> LLMStructuredResult[T]:
        """Gọi client được bọc rồi cộng token."""
        result = await self._inner.generate_structured(
            role=role,
            system=system,
            messages=messages,
            output_type=output_type,
            max_output_tokens=max_output_tokens,
        )
        self._add(result.usage)
        return result


@contextmanager
def _scoped_logging(level: str) -> Iterator[None]:
    """Cấu hình log JSON ra stderr trong phạm vi lệnh, rồi trả lại cấu hình log cũ."""
    root = logging.getLogger()
    saved_handlers, saved_level = root.handlers[:], root.level
    configure_logging(level, stream=sys.stderr)
    try:
        yield
    finally:
        root.handlers[:] = saved_handlers
        root.setLevel(saved_level)


# ----------------------------------------------------------------------------------------
# Đọc đầu vào
# ----------------------------------------------------------------------------------------


def _read_stdin() -> str:
    """Đọc toàn bộ stdin dạng UTF-8."""
    reconfigure = getattr(sys.stdin, "reconfigure", None)
    if reconfigure is not None:
        reconfigure(encoding="utf-8")
    try:
        return sys.stdin.read()
    except UnicodeDecodeError:
        raise InputValidationError(
            "Stdin không phải văn bản UTF-8.", code="input_unreadable"
        ) from None


def _read_text_file(path: Path, option: str) -> str:
    """Đọc file văn bản UTF-8; lỗi thì báo tên tùy chọn, không trích nội dung."""
    try:
        return path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        raise InputValidationError(
            f"Không đọc được file {option} (cần file văn bản UTF-8 tồn tại).",
            code="input_unreadable",
        ) from None


def _read_text_source(source: str, option: str) -> str:
    """Đọc một ô văn bản từ stdin (`-`) hoặc từ file."""
    return _read_stdin() if source == _STDIN_MARK else _read_text_file(Path(source), option)


def _read_cv_bytes(path: Path) -> bytes:
    """Đọc CV dạng bytes để truyền thẳng vào intake (không ghi lại, không giữ)."""
    try:
        return path.read_bytes()
    except OSError:
        raise InputValidationError(
            "Không đọc được file --cv (cần file PDF tồn tại).", code="input_unreadable"
        ) from None


async def _build_candidate(
    args: argparse.Namespace,
    settings: Settings,
    llm: LLMClient,
    language: Language,
    out: TextIO,
) -> CandidateInput:
    """Chạy intake (kiểm tra, ẩn PII, đọc CV) và in số lượng mục đã ẩn."""
    if args.fake:
        jd_text, pitch, skills_text, cv_bytes = SAMPLE_JD, SAMPLE_PITCH, SAMPLE_SKILLS, None
    else:
        jd_text = _read_text_source(args.jd, "--jd")
        pitch = _read_text_source(args.pitch, "--pitch")
        skills_text = _read_text_file(args.skills, "--skills") if args.skills else None
        cv_bytes = _read_cv_bytes(args.cv) if args.cv else None
    result = await build_candidate_input(
        jd_text=jd_text,
        project_pitch=pitch,
        skills_text=skills_text,
        cv_pdf=cv_bytes,
        technical_language=language,
        settings=settings,
        llm=llm,
    )
    del cv_bytes  # không giữ tham chiếu tới bytes CV sau khi intake xong
    counts = ", ".join(f"{label}={n}" for label, n in sorted(result.redaction_counts.items()))
    out.write(f"Đã ẩn thông tin cá nhân: {counts}.\n" if counts else "Không có mục nào cần ẩn.\n")
    return result.candidate


def _build_retriever(settings: Settings, *, fake: bool) -> BankSearcher:
    """Retriever thật từ index trên đĩa; chế độ giả hoặc embedding giả thì kho rỗng khi lệch index.

    Index trên đĩa dựng bằng embedding thật nên không khớp embedding giả; ở chế độ giả đó, lệch
    index không được làm lỗi (hạ `rag_index_strict`, coi như kho rỗng).
    """
    if fake:
        return BankRetriever(None, FakeEmbeddingClient())
    load_settings = settings
    if settings.embedding_provider == "fake":
        load_settings = settings.model_copy(update={"rag_index_strict": False})
    return load_retriever(load_settings, build_embedding_client(settings))


# ----------------------------------------------------------------------------------------
# Vòng phỏng vấn
# ----------------------------------------------------------------------------------------


def _read_input(input_fn: InputFn, out: TextIO) -> tuple[InputKind, str]:
    """Đọc một lượt nhập: lệnh `:` ở dòng đầu, hoặc câu trả lời nhiều dòng tới dòng trống."""
    lines: list[str] = []
    while True:
        out.write(_CONTINUE_PROMPT if lines else _PROMPT)
        out.flush()
        try:
            line = input_fn("")
        except EOFError:
            return ("answer", "\n".join(lines)) if lines else ("eof", "")
        stripped = line.strip()
        if not lines and stripped.startswith(":"):
            return "command", stripped
        if stripped:
            lines.append(line.rstrip())
        elif lines:
            return "answer", "\n".join(lines)


def _show_question(out: TextIO, turn: InterviewTurn) -> None:
    """In câu hỏi hiện tại (chỉ văn bản câu hỏi và giai đoạn, không có dữ liệu rubric)."""
    kind = "hỏi xoáy" if turn.kind == "probe" else "câu chính"
    out.write(f"\n[{turn.stage}] Câu {turn.main_question_index} ({kind}):\n{turn.question}\n")


async def _answer_from_audio(
    path_text: str,
    *,
    stt: SpeechToText | None,
    language: Language,
    glossary: str,
    settings: Settings,
    out: TextIO,
) -> str | None:
    """Trả lời bằng giọng nói; trả transcript đã ẩn PII, hoặc None (đã báo lý do) để hỏi lại."""
    if stt is None:
        out.write("Chưa cấu hình STT (đặt STT_PROVIDER và STT_API_KEY); hãy gõ câu trả lời.\n")
        return None
    if not path_text:
        out.write("Cách dùng: :audio <đường dẫn file âm thanh>\n")
        return None
    try:
        audio = Path(path_text.strip('"')).read_bytes()
    except OSError:
        out.write("Không đọc được file âm thanh.\n")
        return None
    transcription = await transcribe_answer(
        stt, audio, language=language, glossary=glossary, settings=settings, require_wav=False
    )
    del audio  # audio chỉ nằm trong RAM của lời gọi
    out.write(f"Bản ghi giọng nói (đã ẩn thông tin cá nhân):\n{transcription.text}\n")
    return transcription.text


async def _collect_answer(
    *,
    turn_language: Language,
    stt: SpeechToText | None,
    glossary: str,
    settings: Settings,
    input_fn: InputFn,
    out: TextIO,
) -> str | None:
    """Lấy câu trả lời đã ẩn PII cho lượt hiện tại; None nghĩa là người dùng muốn dừng.

    Lỗi nhập liệu (quá dài, âm thanh quá ngắn...) chỉ báo lại và cho nhập lại đúng lượt này.
    """
    while True:
        kind, text = _read_input(input_fn, out)
        if kind == "eof":
            return None
        try:
            if kind == "answer":
                return redact_answer(text, settings=settings)
            command, _, argument = text.partition(" ")
            if command == _COMMAND_QUIT:
                return None
            if command != _COMMAND_AUDIO:
                out.write(
                    f"Lệnh không hợp lệ. Dùng {_COMMAND_AUDIO} <file> hoặc {_COMMAND_QUIT}.\n"
                )
                continue
            answer = await _answer_from_audio(
                argument.strip(),
                stt=stt,
                language=turn_language,
                glossary=glossary,
                settings=settings,
                out=out,
            )
            if answer is not None:
                return answer
        except InputValidationError as exc:
            out.write(f"Lỗi nhập liệu [{exc.code}]: {exc.message} Hãy nhập lại.\n")


async def _run_interview(
    plan: PublicInterviewPlan,
    candidate: CandidateInput,
    session_id: str,
    *,
    interviewer: Interviewer,
    stt: SpeechToText | None,
    settings: Settings,
    input_fn: InputFn,
    out: TextIO,
) -> IsolatedInterviewSessionState:
    """Vòng hỏi-đáp với Agent 2 (chỉ nhận `plan` công khai); trả state cuối khi hết hoặc dừng."""
    glossary = build_stt_glossary(candidate, max_tokens=settings.stt_prompt_max_tokens)
    state = IsolatedInterviewSessionState.from_plan(session_id, plan)
    step = interviewer.start(state, plan, now=datetime.now(UTC))
    out.write("Gõ câu trả lời (kết thúc bằng dòng trống). Lệnh: :audio <file>, :quit\n")
    while step.question_turn is not None and step.language is not None:
        turn = step.question_turn
        _show_question(out, turn)
        answer = await _collect_answer(
            turn_language=step.language,
            stt=stt,
            glossary=glossary,
            settings=settings,
            input_fn=input_fn,
            out=out,
        )
        if answer is None:
            return step.state
        step = await interviewer.respond(
            step.state, plan, turn_id=turn.turn_id, answer=answer, now=datetime.now(UTC)
        )
    out.write("\nBuổi phỏng vấn đã kết thúc.\n")
    return step.state


# ----------------------------------------------------------------------------------------
# Báo cáo
# ----------------------------------------------------------------------------------------


def _format_score(score: float | None) -> str:
    return "chưa chấm" if score is None else f"{score:.1f}/10"


def _bullets(title: str, items: Sequence[str]) -> list[str]:
    return [title, *(f"  - {item}" for item in items)] if items else []


def _format_topics(report: EvaluationReport) -> list[str]:
    lines = ["Chi tiết từng chủ đề:"]
    for topic in report.topics:
        lines.append(f"  - {topic.topic_id} {topic.name}: {_format_score(topic.score)}")
        if topic.status == "not_asked":
            lines.append("      (chưa được hỏi)")
            continue
        lines.extend(f"      đạt: {key}" for key in topic.matched_keys)
        lines.append(f"      key chưa đạt: {topic.missed_key_count}")
        lines.extend(f"      bẫy đã dính: {trap.text}" for trap in topic.triggered_traps)
    return lines


def _format_product_thinking(report: EvaluationReport) -> list[str]:
    pt = report.product_thinking
    lines = [
        f"Product Thinking (báo cáo riêng, không cộng vào điểm): "
        f"{pt.observed_count}/{len(pt.criteria)} tiêu chí",
        f"  {pt.summary}",
    ]
    lines.extend(f"  [{'x' if item.observed else ' '}] {item.criterion}" for item in pt.criteria)
    return lines


def format_report(report: EvaluationReport) -> str:
    """Báo cáo dạng đọc được; chỉ dùng các trường công khai của `EvaluationReport`."""
    lines = [f"Điểm tổng: {_format_score(report.overall_score)}", "Điểm theo nhóm:"]
    lines.extend(
        f"  - {group.group}: {_format_score(group.score)} "
        f"(trọng số hiệu lực {group.effective_weight:.0%})"
        for group in report.group_scores
    )
    lines.extend(_format_topics(report))
    lines.append("Khớp yêu cầu JD:")
    lines.extend(
        f"  - {item.jd_requirement_id} {item.summary}: {item.status}" for item in report.jd_match
    )
    lines.extend(_bullets("Điểm mạnh:", report.strengths))
    lines.extend(_bullets("Điểm yếu:", report.weaknesses))
    lines.extend(_bullets("Kế hoạch cải thiện:", report.improvement_plan))
    lines.extend(_format_product_thinking(report))
    lines.extend(_bullets("Nhận xét văn phong:", report.style.feedback))
    lines.append(report.disclaimer)
    return "\n".join(lines) + "\n"


def _save_report(report: EvaluationReport, path: Path) -> None:
    """Ghi báo cáo công khai ra file JSON UTF-8; từ chối nếu file đã tồn tại."""
    try:
        with path.open("x", encoding="utf-8") as handle:
            handle.write(report.model_dump_json(indent=2))
    except FileExistsError:
        raise InputValidationError(
            "File --save-report đã tồn tại, không ghi đè.", code="report_exists"
        ) from None
    except OSError:
        raise InputValidationError(
            "Không ghi được file --save-report.", code="report_unwritable"
        ) from None


def _print_usage_totals(llm: _CountingLLM) -> None:
    """Tổng số lời gọi và token (chỉ số liệu) ra stderr."""
    print(
        f"Tổng: {llm.calls} lời gọi LLM, {llm.input_tokens} token vào, "
        f"{llm.output_tokens} token ra.",
        file=sys.stderr,
    )


# ----------------------------------------------------------------------------------------
# Điều phối
# ----------------------------------------------------------------------------------------


async def run_session(
    args: argparse.Namespace,
    *,
    settings: Settings,
    llm: LLMClient,
    stt: SpeechToText | None,
    input_fn: InputFn,
    out: TextIO,
) -> int:
    """Chạy một buổi phỏng vấn trọn vẹn và in báo cáo; trả mã thoát.

    `rubric` chỉ là biến cục bộ ở đây: không in, không ghi, không đưa cho Agent 2.
    """
    counting = _CountingLLM(llm)
    language: Language = (
        "vi" if args.fake else (args.language or settings.default_technical_language)
    )
    candidate = await _build_candidate(args, settings, counting, language, out)

    session_id = uuid.uuid4().hex
    retriever = _build_retriever(settings, fake=args.fake)
    out.write("Đang lập kế hoạch phỏng vấn...\n")
    planning = await build_interview_plan(
        session_id, candidate, llm=counting, retriever=retriever, settings=settings
    )
    rubric = planning.rubric
    interviewer = Interviewer(
        counting, limits=FlowLimits.from_settings(settings), settings=settings
    )
    state = await _run_interview(
        planning.plan,
        candidate,
        session_id,
        interviewer=interviewer,
        stt=stt,
        settings=settings,
        input_fn=input_fn,
        out=out,
    )

    answered = [turn for turn in state.turns if turn.answer_raw is not None]
    if not answered:
        out.write("Chưa có câu trả lời nào nên không chấm điểm.\n")
        _print_usage_totals(counting)
        return EXIT_OK
    transcript = Transcript(
        session_id=session_id, technical_language=state.technical_language, turns=answered
    )
    out.write(f"\n{REPORT_SEPARATOR}\n")
    result = await evaluate_session(rubric, transcript, planning.plan, counting, settings=settings)
    out.write(format_report(result.report))
    if args.save_report is not None:
        _save_report(result.report, args.save_report)
        out.write(f"Đã lưu báo cáo vào {args.save_report}.\n")
    _print_usage_totals(counting)
    return EXIT_OK


def _check_args(parser: argparse.ArgumentParser, args: argparse.Namespace) -> None:
    """Kiểm tra tổ hợp tham số trước khi tốn token; sai thì báo lỗi và thoát mã 2."""
    if not args.fake and (args.jd is None or args.pitch is None):
        parser.error("cần --jd và --pitch khi không dùng --fake.")
    if args.jd == _STDIN_MARK and args.pitch == _STDIN_MARK:
        parser.error("chỉ một trong --jd và --pitch được dùng '-' (stdin).")
    path: Path | None = args.save_report
    if path is None:
        return
    if path.suffix.lower() != ".json":
        parser.error("--save-report phải có đuôi .json.")
    if path.exists():
        parser.error("--save-report trỏ tới file đã tồn tại, không ghi đè.")
    if not path.resolve().parent.is_dir():
        parser.error("thư mục của --save-report không tồn tại.")


def _warn_ignored_fake_args(args: argparse.Namespace) -> None:
    """`--fake` luôn dùng dữ liệu mẫu: cảnh báo các tham số đầu vào bị bỏ qua."""
    ignored = [
        name
        for name, value in (
            ("--jd", args.jd),
            ("--pitch", args.pitch),
            ("--skills", args.skills),
            ("--cv", args.cv),
            ("--language", args.language if args.language == "en" else None),
        )
        if value is not None
    ]
    if ignored:
        print(
            f"Cảnh báo: --fake dùng dữ liệu mẫu, bỏ qua {', '.join(ignored)}.",
            file=sys.stderr,
        )


def _resolve_stt(
    settings: Settings, stt: SpeechToText | None, *, fake: bool
) -> SpeechToText | None:
    """STT tiêm vào, hoặc giả (`--fake`), hoặc theo cấu hình; chưa cấu hình thì None."""
    if stt is not None:
        return stt
    if fake:
        return build_fake_stt()
    return None if settings.stt_provider == "unconfigured" else build_stt_client(settings)


def _describe_validation_error(exc: ValidationError) -> str:
    """Tên các trường lỗi (không lấy giá trị đầu vào để khỏi lộ nội dung)."""
    names = sorted({str(error["loc"][0]) for error in exc.errors() if error["loc"]})
    return ", ".join(names) or "không rõ"


def _execute(
    args: argparse.Namespace,
    *,
    input_fn: InputFn,
    out: TextIO,
    settings: Settings | None,
    llm: LLMClient | None,
    stt: SpeechToText | None,
) -> int:
    """Dựng cấu hình, LLM, STT rồi chạy phiên (trong cấu hình log ra stderr)."""
    if args.fake:
        _warn_ignored_fake_args(args)
    # `--fake` không cần `.env`: cấu hình mặc định, không đọc file.
    base = (
        settings
        if settings is not None
        else (Settings(_env_file=None) if args.fake else get_settings())
    )
    run_settings = fake_settings(base) if args.fake else base
    with _scoped_logging(run_settings.log_level):
        run_llm = (
            llm
            if llm is not None
            else (build_fake_llm() if args.fake else build_llm_client(run_settings))
        )
        run_stt = _resolve_stt(run_settings, stt, fake=args.fake)
        return asyncio.run(
            run_session(
                args, settings=run_settings, llm=run_llm, stt=run_stt, input_fn=input_fn, out=out
            )
        )


def main(
    argv: Sequence[str] | None = None,
    *,
    input_fn: InputFn = input,
    out: TextIO | None = None,
    settings: Settings | None = None,
    llm: LLMClient | None = None,
    stt: SpeechToText | None = None,
) -> int:
    """Điểm vào của CLI; `input_fn`, `out`, `settings`, `llm`, `stt` tiêm vào để test."""
    configure_utf8_output()
    stream = out if out is not None else sys.stdout
    parser = _build_parser()
    try:
        args = parser.parse_args(argv)
        _check_args(parser, args)
        return _execute(args, input_fn=input_fn, out=stream, settings=settings, llm=llm, stt=stt)
    except _UsageError:
        return EXIT_INPUT_ERROR
    except KeyboardInterrupt:
        print("\nĐã dừng theo yêu cầu, không chấm điểm.", file=sys.stderr)
        return EXIT_INTERRUPTED
    except ValidationError as exc:
        print(
            f"Lỗi cấu hình hoặc dữ liệu ở trường: {_describe_validation_error(exc)}.",
            file=sys.stderr,
        )
        return EXIT_INPUT_ERROR
    except (InputValidationError, ConfigurationError) as exc:
        print(f"Lỗi [{exc.code}]: {exc.message}", file=sys.stderr)
        return EXIT_INPUT_ERROR
    except AppError as exc:
        print(f"Lỗi [{exc.code}]: {exc.message}", file=sys.stderr)
        return EXIT_PROVIDER_ERROR


if __name__ == "__main__":
    sys.exit(main())
