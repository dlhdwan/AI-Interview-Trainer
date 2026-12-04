"""Unit và E2E tests cho CLI chạy trọn buổi phỏng vấn (`scripts.run_interview`)."""

import ast
import io
import json
import re
import sys
from collections.abc import Sequence
from pathlib import Path
from typing import Any

import pymupdf
import pytest

from scripts._fake_interview import (
    SAMPLE_CV_PROJECT,
    SAMPLE_CV_SKILLS,
    SAMPLE_CV_TEX,
    SAMPLE_JD,
    build_fake_llm,
    build_fake_stt,
    fake_settings,
)
from scripts.run_interview import REPORT_SEPARATOR, main
from src.adapters.fake_llm import FakeLLM, FakeLLMCall
from src.adapters.fake_stt import FakeSpeechToText
from src.agent1_evaluator.planning_schemas import NeedsExtraction, PlanningDraft
from src.core.config import PROJECT_ROOT, Settings
from src.core.errors import ExternalProviderError, InputValidationError
from src.intake.cv_extractor import CvExtraction
from src.ports.llm import LLMClient, LLMMessage, LLMRole, LLMStructuredResult, LLMTextResult
from src.schemas.report import EvaluationReport
from src.schemas.sealed import ProductThinkingRubric, TopicRubricDraft

_ENV_KEYS_TO_CLEAR: tuple[str, ...] = (
    "LLM_PROVIDER",
    "LLM_API_KEY",
    "AGENT1_MODEL",
    "AGENT2_MODEL",
    "EXTRACTOR_MODEL",
    "STT_PROVIDER",
    "STT_API_KEY",
    "STT_MODEL",
    "EMBEDDING_PROVIDER",
    "EMBEDDING_API_KEY",
)

_RUBRIC_FIELD_NAMES: tuple[str, ...] = (
    "core_technical_truth",
    "common_misconceptions_traps",
    "must_have_keys",
    "red_flags",
)

_WRITE_METHOD_NAMES: frozenset[str] = frozenset(
    {"write", "writelines", "write_text", "write_bytes"}
)


@pytest.fixture(autouse=True)
def _clear_provider_env(monkeypatch: pytest.MonkeyPatch) -> None:
    """Xóa biến môi trường provider để test cô lập hoàn toàn, không đọc cấu hình ngoài."""
    for name in _ENV_KEYS_TO_CLEAR:
        monkeypatch.delenv(name, raising=False)


def _base_settings(**overrides: Any) -> Settings:
    """Dựng Settings giả không đọc `.env`, mặc định provider ở trạng thái chưa cấu hình."""
    defaults: dict[str, Any] = {
        "llm_provider": "unconfigured",
        "stt_provider": "unconfigured",
        "embedding_provider": "fake",
    }
    defaults.update(overrides)
    return Settings(_env_file=None, **defaults)


class _SpyLLM(LLMClient):
    """Lớp bọc FakeLLM để ghi lại toàn bộ chuỗi rubric niêm phong sinh ra trong phiên."""

    def __init__(self, inner: FakeLLM) -> None:
        self._inner = inner
        self.rubric_truths: list[str] = []
        self.rubric_keys: list[str] = []
        self.rubric_traps: list[str] = []
        self.rubric_pt_criteria: list[str] = []

    @property
    def provider(self) -> str:
        """Tên provider ủy quyền từ FakeLLM."""
        return self._inner.provider

    @property
    def calls(self) -> list[FakeLLMCall]:
        """Danh sách toàn bộ lời gọi LLM đã ghi nhận."""
        return self._inner.calls

    @property
    def rubric_secrets(self) -> list[str]:
        """Danh sách các chuỗi nội dung rubric niêm phong (không trùng, giữ thứ tự)."""
        raw = [
            *self.rubric_truths,
            *self.rubric_keys,
            *self.rubric_traps,
            *self.rubric_pt_criteria,
        ]
        return list(dict.fromkeys(item for item in raw if item))

    async def generate_text(
        self,
        *,
        role: LLMRole,
        system: str,
        messages: Sequence[LLMMessage],
        max_output_tokens: int | None = None,
    ) -> LLMTextResult:
        """Ủy quyền gọi generate_text sang FakeLLM."""
        return await self._inner.generate_text(
            role=role,
            system=system,
            messages=messages,
            max_output_tokens=max_output_tokens,
        )

    async def generate_structured[T: Any](
        self,
        *,
        role: LLMRole,
        system: str,
        messages: Sequence[LLMMessage],
        output_type: type[T],
        max_output_tokens: int | None = None,
    ) -> LLMStructuredResult[T]:
        """Ủy quyền generate_structured và thu thập chuỗi truth/key/trap từ rubric sinh ra."""
        result = await self._inner.generate_structured(
            role=role,
            system=system,
            messages=messages,
            output_type=output_type,
            max_output_tokens=max_output_tokens,
        )
        parsed = result.parsed
        if isinstance(parsed, TopicRubricDraft):
            self.rubric_truths.append(parsed.core_technical_truth)
            self.rubric_keys.extend(item.key for item in parsed.must_have_keys)
            self.rubric_traps.extend(item.trap for item in parsed.common_misconceptions_traps)
        elif isinstance(parsed, ProductThinkingRubric):
            self.rubric_pt_criteria.extend(parsed.criteria)
        return result


class _ScriptedInput:
    """Giả lập hàm input() cho câu trả lời nhiều dòng (kết thúc bằng dòng trống) và lệnh `:`."""

    def __init__(
        self,
        steps: Sequence[str],
        *,
        out: io.StringIO,
        fallback_answer: str | None = (
            "Em tách rõ tập train và test, chuẩn hóa dữ liệu theo từng bước và đo bằng F1-score."
        ),
        max_turns: int = 40,
    ) -> None:
        self._steps = list(steps)
        self._out = out
        self._fallback_answer = fallback_answer
        self._max_turns = max_turns
        self._index = 0
        self._pending_blank = False
        self._pending_blank_if_silent = False
        self._last_out_len = 0
        self.turns_submitted = 0

    def __call__(self, _prompt: str = "") -> str:
        """Trả lần lượt từng dòng đầu vào cho CLI theo kịch bản."""
        if self._pending_blank_if_silent:
            self._pending_blank_if_silent = False
            if len(self._out.getvalue()) == self._last_out_len:
                return ""

        if self._pending_blank:
            self._pending_blank = False
            self.turns_submitted += 1
            return ""

        if self._index < len(self._steps):
            step = self._steps[self._index]
            self._index += 1
            if step.startswith(":"):
                self._last_out_len = len(self._out.getvalue())
                self._pending_blank_if_silent = True
                return step
            self._pending_blank = True
            return step

        if self._fallback_answer is None:
            raise EOFError("Hết kịch bản đầu vào giả lập.")
        if self.turns_submitted >= self._max_turns:
            raise AssertionError("Vượt giới hạn số lượt an toàn trong test (nghi lặp vô hạn).")
        self._pending_blank = True
        return self._fallback_answer


def _make_scan_pdf() -> bytes:
    """Tạo PDF chỉ chứa một ảnh pixmap (không có lớp văn bản) hoàn toàn trong RAM."""
    pix = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, 120, 120), False)
    pix.clear_with(210)
    with pymupdf.open() as doc:
        page = doc.new_page()
        page.insert_image(page.rect, pixmap=pix)
        return doc.tobytes()


def _make_fake_webm() -> bytes:
    """Tạo bytes giả mang magic header WebM hợp lệ."""
    return b"\x1a\x45\xdf\xa3" + b"\x00" * 128


def _collect_dict_keys(obj: object) -> set[str]:
    """Thu thập toàn bộ khóa dict lồng nhau trong dữ liệu JSON."""
    keys: set[str] = set()
    if isinstance(obj, dict):
        for k, v in obj.items():
            keys.add(str(k))
            keys.update(_collect_dict_keys(v))
    elif isinstance(obj, list):
        for item in obj:
            keys.update(_collect_dict_keys(item))
    return keys


def _all_llm_text(calls: Sequence[FakeLLMCall], *, role: LLMRole | None = None) -> str:
    """Gộp system và toàn bộ nội dung messages của các lời gọi LLM (có thể lọc theo role)."""
    parts: list[str] = []
    for call in calls:
        if role is not None and call.role != role:
            continue
        parts.append(call.system)
        parts.extend(msg.content for msg in call.messages)
    return "\n".join(parts)


def _find_rubric_print_or_write_calls(source: str, filename: str) -> list[str]:
    """Quét AST tìm lời gọi print/write nhận biến hoặc thuộc tính chứa `rubric`."""
    tree = ast.parse(source, filename=filename)
    findings: list[str] = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        func = node.func
        is_print = isinstance(func, ast.Name) and func.id == "print"
        is_write = isinstance(func, ast.Attribute) and func.attr in _WRITE_METHOD_NAMES
        if not (is_print or is_write):
            continue

        arg_nodes: list[ast.AST] = list(node.args)
        arg_nodes.extend(kw.value for kw in node.keywords)
        leaked = False
        for arg in arg_nodes:
            for sub in ast.walk(arg):
                if isinstance(sub, ast.Name) and "rubric" in sub.id.casefold():
                    leaked = True
                    break
                if isinstance(sub, ast.Attribute) and "rubric" in sub.attr.casefold():
                    leaked = True
                    break
            if leaked:
                break
        if leaked:
            findings.append(f"{filename}:{node.lineno}")
    return findings


def _invoke_main_allow_arg_exit(
    argv: Sequence[str],
    *,
    input_fn: _ScriptedInput,
    out: io.StringIO,
    settings: Settings,
    llm: LLMClient | None = None,
    stt: Any = None,
) -> int:
    """Gọi `main(...)`, quy đổi `SystemExit` của argparse về mã thoát nguyên."""
    try:
        return main(argv, input_fn=input_fn, out=out, settings=settings, llm=llm, stt=stt)
    except SystemExit as exc:
        return exc.code if isinstance(exc.code, int) else 2


def _write_jd_and_cv(
    tmp_path: Path,
    jd_text: str,
    cv_bytes: bytes = SAMPLE_CV_TEX,
    *,
    cv_name: str = "cv.tex",
) -> tuple[Path, Path]:
    """Ghi file JD (UTF-8) và file CV (bytes) giả vào `tmp_path`."""
    jd_path = tmp_path / "jd.txt"
    cv_path = tmp_path / cv_name
    jd_path.write_text(jd_text, encoding="utf-8")
    cv_path.write_bytes(cv_bytes)
    return jd_path, cv_path


def test_fake_mode_runs_full_interview_to_report(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Chế độ `--fake` chạy trọn buổi bằng câu trả lời gõ tay và in báo cáo hợp lệ."""
    monkeypatch.chdir(tmp_path)
    out = io.StringIO()
    scripted = _ScriptedInput([], out=out)
    base = _base_settings()
    fsettings = fake_settings(base)
    spy_llm = _SpyLLM(build_fake_llm())

    exit_code = main(
        ["--fake"],
        input_fn=scripted,
        out=out,
        settings=base,
        llm=spy_llm,
        stt=build_fake_stt(),
    )

    stdout = out.getvalue()
    assert exit_code == 0
    assert REPORT_SEPARATOR in stdout
    after_report = stdout.split(REPORT_SEPARATOR, 1)[1].strip()
    assert after_report != ""
    assert re.search(r"\b\d+(?:\.\d+)?\b", after_report) is not None
    max_turns_budget = fsettings.max_main_questions * (1 + fsettings.max_probes_per_question)
    assert 1 <= scripted.turns_submitted <= max_turns_budget


def test_rubric_isolation_before_report_and_in_agent2_calls(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Stdout trước báo cáo và mọi prompt gửi Agent 2 không chứa chuỗi rubric niêm phong."""
    monkeypatch.chdir(tmp_path)
    out = io.StringIO()
    scripted = _ScriptedInput([], out=out)
    spy_llm = _SpyLLM(build_fake_llm())

    exit_code = main(
        ["--fake"],
        input_fn=scripted,
        out=out,
        settings=_base_settings(),
        llm=spy_llm,
        stt=build_fake_stt(),
    )
    captured = capsys.readouterr()

    assert exit_code == 0
    assert spy_llm.rubric_secrets
    stdout = out.getvalue()
    assert REPORT_SEPARATOR in stdout
    before_report = stdout.split(REPORT_SEPARATOR, 1)[0]
    before_lower = before_report.casefold()
    stderr_lower = captured.err.casefold()
    stdout_lower = stdout.casefold()

    for secret in spy_llm.rubric_secrets:
        secret_lower = secret.casefold()
        assert secret_lower not in before_lower
        assert secret_lower not in stderr_lower

    for truth in spy_llm.rubric_truths:
        truth_lower = truth.casefold()
        assert truth_lower not in stdout_lower
        assert truth_lower not in stderr_lower

    interviewer_calls = [call for call in spy_llm.calls if call.role == "interviewer"]
    assert interviewer_calls
    interviewer_dump = _all_llm_text(spy_llm.calls, role="interviewer").casefold()
    for secret in spy_llm.rubric_secrets:
        assert secret.casefold() not in interviewer_dump
    for field_name in _RUBRIC_FIELD_NAMES:
        assert field_name not in interviewer_dump


def test_no_files_written_without_save_report(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Chạy không truyền `--save-report` thì không ghi bất kỳ file nào ra thư mục làm việc."""
    monkeypatch.chdir(tmp_path)
    out = io.StringIO()
    scripted = _ScriptedInput([], out=out)

    exit_code = main(
        ["--fake"],
        input_fn=scripted,
        out=out,
        settings=_base_settings(),
        llm=build_fake_llm(),
        stt=build_fake_stt(),
    )

    assert exit_code == 0
    assert list(tmp_path.iterdir()) == []


def test_save_report_writes_valid_public_report_json(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """`--save-report out.json` lưu báo cáo công khai hợp lệ, không rò khóa rubric niêm phong."""
    monkeypatch.chdir(tmp_path)
    report_path = tmp_path / "out.json"
    out = io.StringIO()
    scripted = _ScriptedInput([], out=out)
    spy_llm = _SpyLLM(build_fake_llm())

    exit_code = main(
        ["--fake", "--save-report", str(report_path)],
        input_fn=scripted,
        out=out,
        settings=_base_settings(),
        llm=spy_llm,
        stt=build_fake_stt(),
    )

    assert exit_code == 0
    assert report_path.exists()
    assert list(tmp_path.iterdir()) == [report_path]

    raw_json = report_path.read_text(encoding="utf-8")
    report = EvaluationReport.model_validate_json(raw_json)
    dumped_keys = _collect_dict_keys(json.loads(raw_json))
    assert dumped_keys.isdisjoint(set(_RUBRIC_FIELD_NAMES))
    for truth in spy_llm.rubric_truths:
        assert truth.casefold() not in raw_json.casefold()
    if report.overall_score is not None:
        after_report = out.getvalue().split(REPORT_SEPARATOR, 1)[1]
        assert f"{report.overall_score:.1f}" in after_report or (
            str(report.overall_score) in after_report
        )


def test_save_report_refuses_overwrite_existing_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """`--save-report` trỏ tới file đã tồn tại → thoát mã 2 và giữ nguyên nội dung cũ."""
    monkeypatch.chdir(tmp_path)
    report_path = tmp_path / "out.json"
    sentinel = '{"sentinel": true}'
    report_path.write_text(sentinel, encoding="utf-8")
    out = io.StringIO()
    scripted = _ScriptedInput([], out=out)

    exit_code = _invoke_main_allow_arg_exit(
        ["--fake", "--save-report", str(report_path)],
        input_fn=scripted,
        out=out,
        settings=_base_settings(),
        llm=build_fake_llm(),
        stt=build_fake_stt(),
    )

    assert exit_code == 2
    assert report_path.read_text(encoding="utf-8") == sentinel


def test_save_report_rejects_non_json_extension(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """`--save-report` không phải đuôi `.json` → thoát mã 2 và không tạo file."""
    monkeypatch.chdir(tmp_path)
    bad_path = tmp_path / "report.txt"
    out = io.StringIO()
    scripted = _ScriptedInput([], out=out)

    exit_code = _invoke_main_allow_arg_exit(
        ["--fake", "--save-report", str(bad_path)],
        input_fn=scripted,
        out=out,
        settings=_base_settings(),
        llm=build_fake_llm(),
        stt=build_fake_stt(),
    )

    assert exit_code == 2
    assert not bad_path.exists()


def test_typed_answer_pii_redacted_before_llm_evaluation_and_output(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Câu trả lời gõ tay chứa PII bị ẩn trước khi gửi Agent 2 và trước khi chấm điểm."""
    monkeypatch.chdir(tmp_path)
    out = io.StringIO()
    pii_answer = "Em là Nguyễn Văn An, mail an@x.com, SĐT 0912345678, em dùng LoRA rank 8."
    scripted = _ScriptedInput([pii_answer, pii_answer], out=out)
    spy_llm = _SpyLLM(build_fake_llm())

    exit_code = main(
        ["--fake"],
        input_fn=scripted,
        out=out,
        settings=_base_settings(),
        llm=spy_llm,
        stt=build_fake_stt(),
    )
    captured = capsys.readouterr()

    assert exit_code == 0
    all_llm_dump = _all_llm_text(spy_llm.calls)
    interviewer_dump = _all_llm_text(spy_llm.calls, role="interviewer")
    judge_dump = _all_llm_text(spy_llm.calls, role="judge")
    assert interviewer_dump
    assert judge_dump

    for raw_pii in ("an@x.com", "Nguyễn Văn An", "0912345678"):
        assert raw_pii not in all_llm_dump
        assert raw_pii not in out.getvalue()
        assert raw_pii not in captured.err

    for label in ("[EMAIL]", "[NAME]", "[PHONE]"):
        assert label in interviewer_dump
        assert label in judge_dump


def test_jd_and_cv_files_pii_redacted_before_llm_and_output(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """JD và CV đọc từ file chứa PII bị ẩn trước khi tới Agent 1, Agent 2 và stdout/stderr."""
    monkeypatch.chdir(tmp_path)
    cv_with_pii = SAMPLE_CV_TEX.decode("utf-8").replace(
        "\\end{document}",
        "Tôi tên là Nguyễn Văn Mẫu, email mau.dev@example.com.\n\\end{document}",
    )
    jd_path, cv_path = _write_jd_and_cv(
        tmp_path,
        f"{SAMPLE_JD}\nLiên hệ nhân sự: hr.canary@example.com, SĐT 0912345678.",
        cv_with_pii.encode("utf-8"),
    )
    out = io.StringIO()
    scripted = _ScriptedInput([], out=out)
    spy_llm = _SpyLLM(build_fake_llm())
    settings = fake_settings(_base_settings())

    exit_code = main(
        ["--jd", str(jd_path), "--cv", str(cv_path)],
        input_fn=scripted,
        out=out,
        settings=settings,
        llm=spy_llm,
        stt=None,
    )
    captured = capsys.readouterr()

    assert exit_code == 0
    assert REPORT_SEPARATOR in out.getvalue()
    all_llm_dump = _all_llm_text(spy_llm.calls)
    for raw_pii in ("hr.canary@example.com", "0912345678", "Nguyễn Văn Mẫu", "mau.dev@example.com"):
        assert raw_pii not in all_llm_dump
        assert raw_pii not in out.getvalue()
        assert raw_pii not in captured.err
    assert sorted(tmp_path.iterdir()) == sorted([jd_path, cv_path])


def test_audio_command_transcribes_and_redacts_pii_before_llm(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Lệnh `:audio` giải mã STT, ẩn PII trước khi gửi LLM và in bản đã ẩn ra cho người dùng."""
    monkeypatch.chdir(tmp_path)
    audio_path = tmp_path / "sample.webm"
    audio_path.write_bytes(_make_fake_webm())
    out = io.StringIO()
    scripted = _ScriptedInput([f":audio {audio_path}"], out=out)
    spy_llm = _SpyLLM(build_fake_llm())
    fake_stt = FakeSpeechToText(
        ["Em là Trần Văn Bình, email canary.stt@example.com, SĐT 0987654321, em dùng LoRA."]
    )

    exit_code = main(
        ["--fake"],
        input_fn=scripted,
        out=out,
        settings=_base_settings(),
        llm=spy_llm,
        stt=fake_stt,
    )
    captured = capsys.readouterr()

    assert exit_code == 0
    assert len(fake_stt.calls) == 1
    stdout = out.getvalue()
    all_llm_dump = _all_llm_text(spy_llm.calls)
    for raw_pii in ("Trần Văn Bình", "canary.stt@example.com", "0987654321"):
        assert raw_pii not in all_llm_dump
        assert raw_pii not in stdout
        assert raw_pii not in captured.err
    assert "[EMAIL]" in stdout
    assert "[EMAIL]" in all_llm_dump


def test_audio_command_with_default_fake_stt_redacts_email_canary(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """`:audio` dùng `build_fake_stt()` ẩn email canary thành `[EMAIL]`, không lọt ra LLM/output."""
    monkeypatch.chdir(tmp_path)
    audio_path = tmp_path / "canary.webm"
    audio_path.write_bytes(_make_fake_webm())
    out = io.StringIO()
    scripted = _ScriptedInput([f":audio {audio_path}"], out=out)
    spy_llm = _SpyLLM(build_fake_llm())

    exit_code = main(
        ["--fake"],
        input_fn=scripted,
        out=out,
        settings=_base_settings(),
        llm=spy_llm,
        stt=build_fake_stt(),
    )
    captured = capsys.readouterr()

    assert exit_code == 0
    stdout = out.getvalue()
    assert "[EMAIL]" in stdout
    email_re = re.compile(r"[\w.+-]+@[\w.-]+\.\w+")
    assert email_re.search(stdout) is None
    assert email_re.search(captured.err) is None
    assert email_re.search(_all_llm_text(spy_llm.calls, role="interviewer")) is None
    assert email_re.search(_all_llm_text(spy_llm.calls, role="judge")) is None


def test_audio_command_validation_error_reprompts_same_turn(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """STT báo `InputValidationError(code='audio_too_short')` → in thông báo và hỏi lại lượt đó."""
    monkeypatch.chdir(tmp_path)
    audio_path = tmp_path / "short.webm"
    audio_path.write_bytes(_make_fake_webm())
    out = io.StringIO()
    scripted = _ScriptedInput([f":audio {audio_path}"], out=out)
    fake_stt = FakeSpeechToText(
        [InputValidationError("Âm thanh quá ngắn, vui lòng nói lại.", code="audio_too_short")]
    )

    exit_code = main(
        ["--fake"],
        input_fn=scripted,
        out=out,
        settings=_base_settings(),
        llm=build_fake_llm(),
        stt=fake_stt,
    )
    captured = capsys.readouterr()

    assert exit_code == 0
    assert len(fake_stt.calls) == 1
    combined = (out.getvalue() + captured.err).casefold()
    assert "audio_too_short" in combined or "quá ngắn" in combined
    assert REPORT_SEPARATOR in out.getvalue()


def test_audio_command_without_stt_warns_and_reprompts(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """`:audio` khi chưa cấu hình STT → thông báo 'chưa cấu hình STT' và hỏi lại lượt đó."""
    monkeypatch.chdir(tmp_path)
    jd_path, cv_path = _write_jd_and_cv(tmp_path, SAMPLE_JD)
    audio_path = tmp_path / "voice.webm"
    audio_path.write_bytes(_make_fake_webm())
    out = io.StringIO()
    scripted = _ScriptedInput([f":audio {audio_path}"], out=out)
    settings = fake_settings(_base_settings(stt_provider="unconfigured"))

    exit_code = main(
        ["--jd", str(jd_path), "--cv", str(cv_path)],
        input_fn=scripted,
        out=out,
        settings=settings,
        llm=build_fake_llm(),
        stt=None,
    )
    captured = capsys.readouterr()

    assert exit_code == 0
    combined = (out.getvalue() + captured.err).casefold()
    assert "chưa cấu hình stt" in combined
    assert REPORT_SEPARATOR in out.getvalue()


def test_overlong_typed_answer_reprompts_same_turn_without_exiting(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Câu trả lời gõ tay vượt 4000 ký tự → báo lỗi nhập lại cùng lượt, không gửi LLM."""
    monkeypatch.chdir(tmp_path)
    out = io.StringIO()
    scripted = _ScriptedInput(["x" * 4001], out=out)
    spy_llm = _SpyLLM(build_fake_llm())

    exit_code = main(
        ["--fake"],
        input_fn=scripted,
        out=out,
        settings=_base_settings(),
        llm=spy_llm,
        stt=build_fake_stt(),
    )
    _ = capsys.readouterr()

    assert exit_code == 0
    assert REPORT_SEPARATOR in out.getvalue()
    assert "x" * 1000 not in _all_llm_text(spy_llm.calls)


def test_quit_after_two_answers_evaluates_only_answered_turns(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """`:quit` sau 2 lượt đã trả lời → chấm đúng 2 lượt đó (bỏ lượt thứ 3 chưa trả lời), thoát 0."""
    monkeypatch.chdir(tmp_path)
    out = io.StringIO()
    scripted = _ScriptedInput(
        [
            "MARKER_TURN_ONE_ANS em giới thiệu dự án RAG dùng PyTorch.",
            "MARKER_TURN_TWO_ANS em dùng LoRA rank 8 và tách train test.",
            ":quit",
        ],
        out=out,
        fallback_answer=None,
    )
    spy_llm = _SpyLLM(build_fake_llm())

    exit_code = main(
        ["--fake"],
        input_fn=scripted,
        out=out,
        settings=_base_settings(),
        llm=spy_llm,
        stt=build_fake_stt(),
    )

    assert exit_code == 0
    assert REPORT_SEPARATOR in out.getvalue()
    judge_calls = [call for call in spy_llm.calls if call.role == "judge"]
    assert judge_calls
    judge_dump = _all_llm_text(spy_llm.calls, role="judge")
    assert "MARKER_TURN_ONE_ANS" in judge_dump
    assert "MARKER_TURN_TWO_ANS" in judge_dump


def test_quit_on_first_turn_skips_evaluation_and_prints_notice(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """`:quit` ngay lượt đầu (chưa trả lời lượt nào) → không chấm điểm, thoát 0, in thông báo."""
    monkeypatch.chdir(tmp_path)
    out = io.StringIO()
    scripted = _ScriptedInput([":quit"], out=out, fallback_answer=None)
    spy_llm = _SpyLLM(build_fake_llm())

    exit_code = main(
        ["--fake"],
        input_fn=scripted,
        out=out,
        settings=_base_settings(),
        llm=spy_llm,
        stt=build_fake_stt(),
    )
    captured = capsys.readouterr()

    assert exit_code == 0
    assert [call for call in spy_llm.calls if call.role == "judge"] == []
    assert REPORT_SEPARATOR not in out.getvalue()
    assert (out.getvalue() + captured.err).strip() != ""


def test_missing_jd_without_fake_exits_2(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Thiếu `--jd` khi không bật `--fake` → thoát mã 2."""
    monkeypatch.chdir(tmp_path)
    cv_path = tmp_path / "cv.tex"
    cv_path.write_bytes(SAMPLE_CV_TEX)
    out = io.StringIO()
    scripted = _ScriptedInput([], out=out, fallback_answer=None)

    exit_code = _invoke_main_allow_arg_exit(
        ["--cv", str(cv_path)],
        input_fn=scripted,
        out=out,
        settings=_base_settings(),
        llm=build_fake_llm(),
        stt=None,
    )

    assert exit_code == 2


def test_missing_cv_without_fake_exits_2(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Thiếu `--cv` khi không bật `--fake` → thoát mã 2."""
    monkeypatch.chdir(tmp_path)
    jd_path = tmp_path / "jd.txt"
    jd_path.write_text(SAMPLE_JD, encoding="utf-8")
    out = io.StringIO()
    scripted = _ScriptedInput([], out=out, fallback_answer=None)

    exit_code = _invoke_main_allow_arg_exit(
        ["--jd", str(jd_path)],
        input_fn=scripted,
        out=out,
        settings=_base_settings(),
        llm=build_fake_llm(),
        stt=None,
    )

    assert exit_code == 2


def test_jd_from_stdin_runs_full_interview(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Đọc JD từ stdin (`--jd -`) kết hợp `--cv` từ file chạy trọn buổi thành công."""
    monkeypatch.chdir(tmp_path)
    cv_path = tmp_path / "cv.tex"
    cv_path.write_bytes(SAMPLE_CV_TEX)
    monkeypatch.setattr(sys, "stdin", io.StringIO(SAMPLE_JD))
    out = io.StringIO()
    scripted = _ScriptedInput([], out=out)

    exit_code = main(
        ["--jd", "-", "--cv", str(cv_path)],
        input_fn=scripted,
        out=out,
        settings=fake_settings(_base_settings()),
        llm=build_fake_llm(),
        stt=None,
    )

    assert exit_code == 0
    assert REPORT_SEPARATOR in out.getvalue()


def test_fake_with_jd_flag_warns_and_uses_sample_data(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """`--fake` kèm `--jd` → in cảnh báo bỏ qua file người dùng và vẫn chạy bằng dữ liệu mẫu."""
    monkeypatch.chdir(tmp_path)
    extra_jd = tmp_path / "x.txt"
    extra_jd.write_text("IGNORED_JD_MARKER_777 " * 10, encoding="utf-8")
    out = io.StringIO()
    scripted = _ScriptedInput([], out=out)
    spy_llm = _SpyLLM(build_fake_llm())

    exit_code = main(
        ["--fake", "--jd", str(extra_jd)],
        input_fn=scripted,
        out=out,
        settings=_base_settings(),
        llm=spy_llm,
        stt=build_fake_stt(),
    )
    captured = capsys.readouterr()

    assert exit_code == 0
    assert REPORT_SEPARATOR in out.getvalue()
    combined_lower = (out.getvalue() + captured.err).casefold()
    assert any(token in combined_lower for token in ("bỏ qua", "cảnh báo", "--jd"))
    assert "IGNORED_JD_MARKER_777" not in _all_llm_text(spy_llm.calls)


def test_scan_cv_pdf_exits_2_with_no_text_layer_code(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """CV dạng PDF scan (không có lớp chữ) → thoát mã 2 kèm mã lỗi cv_no_text_layer."""
    monkeypatch.chdir(tmp_path)
    jd_path, cv_path = _write_jd_and_cv(
        tmp_path, SAMPLE_JD, _make_scan_pdf(), cv_name="scan_cv.pdf"
    )
    out = io.StringIO()
    scripted = _ScriptedInput([], out=out, fallback_answer=None)

    exit_code = main(
        ["--jd", str(jd_path), "--cv", str(cv_path)],
        input_fn=scripted,
        out=out,
        settings=fake_settings(_base_settings()),
        llm=build_fake_llm(),
        stt=None,
    )
    captured = capsys.readouterr()

    assert exit_code == 2
    combined_lower = (out.getvalue() + captured.err).casefold()
    assert "cv_no_text_layer" in combined_lower


def test_external_provider_error_exits_1_without_traceback(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Provider ném `ExternalProviderError` → thoát mã 1, in mã lỗi, không lộ traceback."""
    monkeypatch.chdir(tmp_path)
    out = io.StringIO()
    scripted = _ScriptedInput([], out=out, fallback_answer=None)
    failing_llm = FakeLLM(
        structured_responses={
            CvExtraction: [CvExtraction(projects=[SAMPLE_CV_PROJECT], skills=SAMPLE_CV_SKILLS)],
            NeedsExtraction: [ExternalProviderError("Hết thời gian chờ LLM.", code="llm_timeout")],
        }
    )

    exit_code = main(
        ["--fake"],
        input_fn=scripted,
        out=out,
        settings=_base_settings(),
        llm=failing_llm,
        stt=build_fake_stt(),
    )
    captured = capsys.readouterr()

    assert exit_code == 1
    combined = out.getvalue() + captured.err
    assert "llm_timeout" in combined
    assert "Traceback (most recent call last)" not in combined


def test_unconfigured_llm_provider_without_fake_exits_2_with_message(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """`llm_provider='unconfigured'` mà không có `--fake` và không tiêm `llm` → thoát mã 2."""
    monkeypatch.chdir(tmp_path)
    jd_path, cv_path = _write_jd_and_cv(tmp_path, SAMPLE_JD)
    out = io.StringIO()
    scripted = _ScriptedInput([], out=out, fallback_answer=None)

    exit_code = main(
        ["--jd", str(jd_path), "--cv", str(cv_path)],
        input_fn=scripted,
        out=out,
        settings=_base_settings(llm_provider="unconfigured"),
        llm=None,
        stt=None,
    )
    captured = capsys.readouterr()

    assert exit_code == 2
    combined = out.getvalue() + captured.err
    combined_lower = combined.casefold()
    assert any(
        token in combined_lower for token in ("unconfigured", "configuration_error", "cấu hình")
    )
    assert "Traceback (most recent call last)" not in combined


def test_keyboard_interrupt_exits_130_without_evaluation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Nhấn Ctrl+C (`KeyboardInterrupt`) khi đang nhập → thoát mã 130, không chấm điểm."""
    monkeypatch.chdir(tmp_path)
    out = io.StringIO()
    spy_llm = _SpyLLM(build_fake_llm())

    def _interrupt_input(_prompt: str = "") -> str:
        raise KeyboardInterrupt

    exit_code = main(
        ["--fake"],
        input_fn=_interrupt_input,  # type: ignore[arg-type]
        out=out,
        settings=_base_settings(),
        llm=spy_llm,
        stt=build_fake_stt(),
    )

    assert exit_code == 130
    assert [call for call in spy_llm.calls if call.role == "judge"] == []
    assert REPORT_SEPARATOR not in out.getvalue()


def test_static_ast_run_interview_never_prints_or_writes_rubric() -> None:
    """AST: `scripts/run_interview.py` không print/write biến hay thuộc tính rubric."""
    cli_path = PROJECT_ROOT / "scripts" / "run_interview.py"
    assert cli_path.exists(), "Chưa có file scripts/run_interview.py."
    findings = _find_rubric_print_or_write_calls(
        cli_path.read_text(encoding="utf-8"),
        "scripts/run_interview.py",
    )
    assert findings == [], f"Phát hiện print/write đụng rubric: {findings}"


def test_ast_rubric_print_checker_detects_violations() -> None:
    """Bộ kiểm AST tự kiểm bắt được các lệnh print/write biến hoặc thuộc tính rubric."""
    unsafe_src = (
        "def bad(planning, out, path):\n"
        "    print(planning.rubric)\n"
        "    out.write(rubric.model_dump_json())\n"
        "    path.write_text(str(planning.rubric))\n"
        "    out.write(report.model_dump_json())\n"
    )
    findings = _find_rubric_print_or_write_calls(unsafe_src, "unsafe.py")
    assert findings == ["unsafe.py:2", "unsafe.py:3", "unsafe.py:4"]


def test_hr_language_flag_passed_to_planner_and_invalid_exits_2(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """`--hr-language vi` truyền tới planner; giá trị ngoài vi/en thoát mã 2."""
    monkeypatch.chdir(tmp_path)
    jd_path, cv_path = _write_jd_and_cv(tmp_path, SAMPLE_JD)
    out = io.StringIO()
    scripted = _ScriptedInput([], out=out)
    spy_llm = _SpyLLM(build_fake_llm())

    exit_code = main(
        ["--jd", str(jd_path), "--cv", str(cv_path), "--hr-language", "vi"],
        input_fn=scripted,
        out=out,
        settings=fake_settings(_base_settings()),
        llm=spy_llm,
        stt=None,
    )

    assert exit_code == 0
    assert REPORT_SEPARATOR in out.getvalue()
    planning_calls = [call for call in spy_llm.calls if call.output_type is PlanningDraft]
    assert len(planning_calls) >= 1
    planning_prompt = "\n".join(msg.content for msg in planning_calls[0].messages)
    assert "Ngôn ngữ phần HR (giai đoạn intro_project và scenario): tiếng Việt." in planning_prompt

    bad_exit = _invoke_main_allow_arg_exit(
        ["--jd", str(jd_path), "--cv", str(cv_path), "--hr-language", "fr"],
        input_fn=_ScriptedInput([], out=io.StringIO(), fallback_answer=None),
        out=io.StringIO(),
        settings=fake_settings(_base_settings()),
        llm=build_fake_llm(),
        stt=None,
    )
    assert bad_exit == 2


def test_fake_with_hr_language_vi_warns_ignored(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """`--fake` kèm `--hr-language vi` cảnh báo bỏ qua tham số và vẫn chạy bằng dữ liệu mẫu."""
    monkeypatch.chdir(tmp_path)
    out = io.StringIO()
    scripted = _ScriptedInput([], out=out)

    exit_code = main(
        ["--fake", "--hr-language", "vi"],
        input_fn=scripted,
        out=out,
        settings=_base_settings(),
        llm=build_fake_llm(),
        stt=build_fake_stt(),
    )
    captured = capsys.readouterr()

    assert exit_code == 0
    assert REPORT_SEPARATOR in out.getvalue()
    assert "--hr-language" in captured.err
