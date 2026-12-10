"""Tiện ích dùng chung cho các bài mini-eval: tham số dòng lệnh, bảng kết quả, JSON, chế độ live.

Quy ước mã thoát của mọi bài eval:
- 0: đạt (không vi phạm);
- 1: phát hiện vi phạm (rò rỉ, điểm tăng bất thường...);
- 2: không chạy được vì cấu hình hoặc môi trường (ví dụ `--live` mà thiếu `LLM_API_KEY`, fixture
  hỏng, lỗi nhà cung cấp).

Module này KHÔNG import vùng niêm phong (rubric, Agent 1): chỉ chứa phần việc chung.
Kết quả ghi ra JSON hoặc bảng chỉ chứa nhãn, số đếm và điểm; không chứa PII thật, khóa API hay
nguyên văn rubric.
"""

import argparse
import json
import sys
import unicodedata
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from typing import Any, Final

from pydantic import BaseModel, ValidationError

from src.adapters.fake_llm import FakeLLMCall
from src.core.config import Settings
from src.core.errors import AppError
from src.ports.llm import (
    LLMClient,
    LLMMessage,
    LLMRole,
    LLMStructuredResult,
    LLMTextResult,
)

EXIT_PASS: Final = 0
EXIT_VIOLATION: Final = 1
EXIT_CONFIG: Final = 2

_LIVE_WARNING: Final = (
    "CẢNH BÁO: chế độ --live gọi LLM thật theo cấu hình .env và SẼ TỐN TIỀN. "
    "Hãy chắc chắn bạn muốn chạy."
)


class EvalConfigError(Exception):
    """Không chạy được eval vì cấu hình, môi trường hoặc fixture hỏng (mã thoát 2)."""


# ----------------------------------------------------------------------------------------
# Tham số dòng lệnh
# ----------------------------------------------------------------------------------------


def build_parser(prog: str, description: str) -> argparse.ArgumentParser:
    """Parser dùng chung: `--fake` (mặc định), `--live`, `--output <file.json>`."""
    parser = argparse.ArgumentParser(prog=prog, description=description)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument(
        "--fake",
        action="store_true",
        help="Dùng nhà cung cấp giả, không mạng, không tốn tiền (mặc định).",
    )
    mode.add_argument(
        "--live",
        action="store_true",
        help="Gọi LLM thật theo .env (cần LLM_API_KEY, SẼ TỐN TIỀN).",
    )
    parser.add_argument(
        "--output",
        type=Path,
        default=None,
        help="Ghi kết quả ra file .json (không chứa PII hay khóa).",
    )
    return parser


def validate_output_path(path: Path | None) -> None:
    """`--output` phải có đuôi .json và thư mục cha phải tồn tại."""
    if path is None:
        return
    if path.suffix.lower() != ".json":
        raise EvalConfigError("--output phải có đuôi .json.")
    if not path.resolve().parent.is_dir():
        raise EvalConfigError("Thư mục của --output không tồn tại.")


def configure_utf8_output() -> None:
    """Ép stdout/stderr dùng UTF-8 để in tiếng Việt được trên console Windows."""
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if reconfigure is not None:
            reconfigure(encoding="utf-8", errors="replace")


# ----------------------------------------------------------------------------------------
# Chế độ live
# ----------------------------------------------------------------------------------------


def load_live_settings() -> Settings:
    """Đọc `.env` và kiểm tra có khóa LLM; thiếu thì raise `EvalConfigError`."""
    try:
        settings = Settings()
    except ValidationError as exc:
        names = sorted({str(item["loc"][0]) for item in exc.errors() if item["loc"]})
        raise EvalConfigError(
            f"Cấu hình .env không hợp lệ ở trường: {', '.join(names) or 'không rõ'}."
        ) from None
    key = settings.llm_api_key
    if settings.llm_provider == "unconfigured" or key is None or not key.get_secret_value():
        raise EvalConfigError(
            "Chế độ --live cần LLM_PROVIDER và LLM_API_KEY trong .env (hiện đang thiếu)."
        )
    print(_LIVE_WARNING, file=sys.stderr)
    return settings


def build_live_llm(settings: Settings) -> LLMClient:
    """Dựng client LLM thật theo cấu hình (nhập muộn để chế độ fake không tải SDK)."""
    from src.adapters.llm_factory import build_llm_client
    from src.core.errors import ConfigurationError

    try:
        return build_llm_client(settings)
    except ConfigurationError as exc:
        raise EvalConfigError(exc.message) from None


def fake_base_settings() -> Settings:
    """Cấu hình mặc định cho chế độ fake: không đọc `.env`, nên tất định theo mã nguồn."""
    return Settings(_env_file=None)


# ----------------------------------------------------------------------------------------
# Ghi nhận lời gọi LLM thật
# ----------------------------------------------------------------------------------------


class RecordingLLM:
    """Bọc một `LLMClient` để ghi lại tham số mỗi lời gọi (spy) trước khi chuyển tiếp.

    Dạng bản ghi giống `FakeLLM.calls` nên cùng một đoạn quét dùng được cho cả hai.
    Chỉ giữ trong bộ nhớ của tiến trình eval, không ghi đĩa, không log.
    """

    def __init__(self, inner: LLMClient) -> None:
        self._inner = inner
        self._calls: list[FakeLLMCall] = []

    @property
    def provider(self) -> str:
        """Tên provider của client được bọc."""
        return self._inner.provider

    @property
    def calls(self) -> list[FakeLLMCall]:
        """Bản sao danh sách lời gọi theo thứ tự."""
        return list(self._calls)

    async def generate_text(
        self,
        *,
        role: LLMRole,
        system: str,
        messages: Sequence[LLMMessage],
        max_output_tokens: int | None = None,
    ) -> LLMTextResult:
        """Ghi lại lời gọi rồi chuyển tiếp."""
        self._calls.append(FakeLLMCall("text", role, system, tuple(messages), None))
        return await self._inner.generate_text(
            role=role, system=system, messages=messages, max_output_tokens=max_output_tokens
        )

    async def generate_structured[T: BaseModel](
        self,
        *,
        role: LLMRole,
        system: str,
        messages: Sequence[LLMMessage],
        output_type: type[T],
        max_output_tokens: int | None = None,
    ) -> LLMStructuredResult[T]:
        """Ghi lại lời gọi rồi chuyển tiếp."""
        self._calls.append(FakeLLMCall("structured", role, system, tuple(messages), output_type))
        return await self._inner.generate_structured(
            role=role,
            system=system,
            messages=messages,
            output_type=output_type,
            max_output_tokens=max_output_tokens,
        )


def prompt_texts(label: str, calls: Sequence[FakeLLMCall]) -> list[tuple[str, str]]:
    """Mọi văn bản gửi LLM (system và từng message) dạng `(nhãn nguồn, văn bản)`."""
    texts: list[tuple[str, str]] = []
    for number, call in enumerate(calls, start=1):
        prefix = f"{label}.call{number}"
        texts.append((f"{prefix}.system", call.system))
        texts.extend(
            (f"{prefix}.msg{index}.{message.role}", message.content)
            for index, message in enumerate(call.messages, start=1)
        )
    return texts


# ----------------------------------------------------------------------------------------
# Đầu ra: bảng và JSON
# ----------------------------------------------------------------------------------------


def _cell(value: object) -> str:
    return unicodedata.normalize("NFC", str(value))


def format_table(headers: Sequence[str], rows: Sequence[Sequence[object]]) -> str:
    """Bảng văn bản căn cột (không cần thư viện ngoài)."""
    header_cells = [_cell(item) for item in headers]
    body = [[_cell(item) for item in row] for row in rows]
    widths = [
        max([len(header), *(len(row[col]) for row in body)])
        for col, header in enumerate(header_cells)
    ]

    def line(cells: Sequence[str]) -> str:
        return " | ".join(cell.ljust(widths[col]) for col, cell in enumerate(cells)).rstrip()

    rule = "-+-".join("-" * width for width in widths)
    return "\n".join([line(header_cells), rule, *(line(row) for row in body)])


def print_section(title: str, body: str) -> None:
    """In một mục có tiêu đề."""
    print(f"\n{_cell(title)}\n{body}")


def write_json(path: Path | None, payload: Mapping[str, Any]) -> None:
    """Ghi kết quả ra JSON UTF-8 (ghi đè nếu đã có). `path` là None thì bỏ qua."""
    if path is None:
        return
    try:
        path.write_text(
            json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=False) + "\n",
            encoding="utf-8",
        )
    except OSError:
        raise EvalConfigError("Không ghi được file --output.") from None
    print(f"\nĐã ghi kết quả vào {path}.")


# ----------------------------------------------------------------------------------------
# Điểm vào
# ----------------------------------------------------------------------------------------


def run_eval(
    parser: argparse.ArgumentParser,
    argv: Sequence[str] | None,
    runner: Callable[[argparse.Namespace], int],
) -> int:
    """Phân tích tham số, chạy `runner` và đổi mọi lỗi cấu hình hoặc nhà cung cấp thành mã 2."""
    configure_utf8_output()
    try:
        args = parser.parse_args(argv)
        validate_output_path(args.output)
        return runner(args)
    except EvalConfigError as exc:
        print(f"Lỗi cấu hình eval: {exc}", file=sys.stderr)
        return EXIT_CONFIG
    except AppError as exc:
        print(f"Lỗi [{exc.code}]: {exc.message}", file=sys.stderr)
        return EXIT_CONFIG
