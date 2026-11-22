"""Unit tests xác minh luật ruff TID251/TID252 và ranh giới cô lập rubric."""

import ast
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from src.core.config import PROJECT_ROOT

FORBIDDEN_RUBRIC_FIELDS: frozenset[str] = frozenset(
    {
        "must_have_keys",
        "red_flags",
        "common_misconceptions_traps",
        "core_technical_truth",
        "key",
        "trap",
        "penalty",
        "points",
        "expected_answer",
    }
)


def _find_ruff_executable() -> str:
    """Tìm đường dẫn thực thi ruff trong virtualenv hiện tại hoặc trên PATH."""
    scripts_dir = Path(sys.executable).parent
    for candidate in ("ruff.exe", "ruff"):
        candidate_path = scripts_dir / candidate
        if candidate_path.exists():
            return str(candidate_path)

    discovered = shutil.which("ruff")
    if discovered:
        return discovered
    raise FileNotFoundError("Không tìm thấy binary ruff để kiểm tra luật import.")


def _run_ruff_on_stdin(relative_path: str, code: str) -> subprocess.CompletedProcess[str]:
    """Chạy ruff check trên đoạn mã giả lập tại đường dẫn chỉ định."""
    ruff_bin = _find_ruff_executable()
    target_path = PROJECT_ROOT / relative_path
    return subprocess.run(
        [ruff_bin, "check", "--no-cache", "--stdin-filename", str(target_path), "-"],
        input=code,
        text=True,
        capture_output=True,
        cwd=PROJECT_ROOT,
        check=False,
    )


@pytest.mark.parametrize(
    "relative_path",
    [
        "src/agent2_interviewer/interviewer.py",
        "src/interview_flow.py",
        "src/api/routes/sessions.py",
        "src/core/config.py",
        "src/schemas/public.py",
        "src/knowledge/notes_markdown.py",
        "src/ports/embedding.py",
        "src/adapters/fastembed_embedding.py",
        "scripts/ocr_ingest.py",
    ],
)
@pytest.mark.parametrize(
    "module_name",
    [
        "src.schemas.sealed",
        "src.agent1_evaluator.retriever",
    ],
)
def test_banned_rubric_and_retriever_imports_blocked_outside_agent1(
    relative_path: str,
    module_name: str,
) -> None:
    """Chặn import rubric niêm phong và retriever ngoài vùng Agent 1 bằng TID251."""
    snippet = f"import {module_name} as blocked\n\n_ = blocked\n"
    result = _run_ruff_on_stdin(relative_path, snippet)

    assert result.returncode != 0
    assert "TID251" in result.stdout


@pytest.mark.parametrize(
    "relative_path",
    [
        "src/api/routes/sessions.py",
        "src/agent2_interviewer/interviewer.py",
        "src/interview_flow.py",
        "src/schemas/public.py",
        "src/knowledge/notes_markdown.py",
        "scripts/ocr_ingest.py",
    ],
)
@pytest.mark.parametrize(
    "snippet",
    [
        "import src.agent1_evaluator.bank_index as blocked\n\n_ = blocked\n",
        "from src.agent1_evaluator import bank_index\n\n_ = bank_index\n",
        "from src.agent1_evaluator.bank_validation import load_concept_bank\n\n"
        "_ = load_concept_bank\n",
    ],
)
def test_agent1_evaluator_package_blocked_outside_boundary(
    relative_path: str,
    snippet: str,
) -> None:
    """Chặn cả import trực tiếp lẫn from-import package src.agent1_evaluator ngoài vùng cho phép."""
    result = _run_ruff_on_stdin(relative_path, snippet)

    assert result.returncode != 0
    assert "TID251" in result.stdout


def test_relative_import_blocked_in_agent2() -> None:
    """Chặn import tương đối để không lách luật cấm import rubric bằng TID252."""
    snippet = "from ..schemas import sealed\n\n_ = sealed\n"
    result = _run_ruff_on_stdin("src/agent2_interviewer/interviewer.py", snippet)

    assert result.returncode != 0
    assert "TID252" in result.stdout


@pytest.mark.parametrize(
    "relative_path",
    [
        "src/agent1_evaluator/planner.py",
        "src/agent1_evaluator/bank_index.py",
        "src/agent1_evaluator/bank_validation.py",
        "src/worker/tasks.py",
        "src/adapters/sealed_store.py",
        "tests/test_schemas_sealed.py",
    ],
)
def test_sealed_rubric_import_allowed_inside_agent1_boundary(relative_path: str) -> None:
    """Cho phép import src.schemas.sealed trong Agent 1, worker, sealed_store và test schema."""
    snippet = "import src.schemas.sealed as sealed\n\n_ = sealed\n"
    result = _run_ruff_on_stdin(relative_path, snippet)

    assert result.returncode == 0, result.stdout + result.stderr


@pytest.mark.parametrize(
    "relative_path",
    [
        "src/agent1_evaluator/planner.py",
        "src/worker/tasks.py",
    ],
)
def test_retriever_import_allowed_inside_agent1_boundary(relative_path: str) -> None:
    """Cho phép import src.agent1_evaluator.retriever trong Agent 1 và worker."""
    snippet = "import src.agent1_evaluator.retriever as retriever\n\n_ = retriever\n"
    result = _run_ruff_on_stdin(relative_path, snippet)

    assert result.returncode == 0, result.stdout + result.stderr


@pytest.mark.parametrize(
    "relative_path",
    [
        "scripts/validate_bank.py",
        "scripts/ingest_notes.py",
        "tests/test_bank_validation.py",
        "tests/test_bank_index.py",
    ],
)
def test_agent1_evaluator_import_allowed_for_exempt_offline_scripts_and_tests(
    relative_path: str,
) -> None:
    """Cho phép script offline và test kho được miễn trừ import từ src.agent1_evaluator."""
    snippet = "import src.agent1_evaluator.bank_index as bank_index\n\n_ = bank_index\n"
    result = _run_ruff_on_stdin(relative_path, snippet)

    assert result.returncode == 0, result.stdout + result.stderr


def _imports_sealed_module(file_path: Path) -> bool:
    """Kiểm tra bằng AST xem file Python có import trực tiếp src.schemas.sealed hay không."""
    tree = ast.parse(file_path.read_text(encoding="utf-8"), filename=str(file_path))
    for node in ast.walk(tree):
        if isinstance(node, ast.Import) and any(
            alias.name == "src.schemas.sealed" or alias.name.startswith("src.schemas.sealed.")
            for alias in node.names
        ):
            return True
        if isinstance(node, ast.ImportFrom):
            module = node.module or ""
            if module == "src.schemas.sealed" or module.startswith("src.schemas.sealed."):
                return True
            if module == "src.schemas" and any(alias.name == "sealed" for alias in node.names):
                return True
    return False


def test_no_file_outside_whitelist_directly_imports_sealed_schema() -> None:
    """Không file nào ngoài danh sách trắng được import trực tiếp src.schemas.sealed."""
    allowed_exact = {
        "src/adapters/sealed_store.py",
        "tests/test_schemas_sealed.py",
    }
    allowed_prefixes = (
        "src/agent1_evaluator/",
        "src/worker/",
    )

    offenders: list[str] = []
    for root_name in ("src", "scripts", "tests", "eval"):
        root_dir = PROJECT_ROOT / root_name
        if not root_dir.exists():
            continue
        for py_file in root_dir.rglob("*.py"):
            rel = py_file.relative_to(PROJECT_ROOT).as_posix()
            if rel in allowed_exact or rel.startswith(allowed_prefixes):
                continue
            if _imports_sealed_module(py_file):
                offenders.append(rel)

    assert offenders == [], f"Phát hiện import src.schemas.sealed ngoài vùng cho phép: {offenders}"


@pytest.mark.parametrize(
    "module_name",
    [
        "src.schemas.public",
        "src.knowledge.sources",
        "src.knowledge.notes_markdown",
        "src.knowledge.tokenizer",
        "src.knowledge.pdf_text",
        "src.ports.embedding",
        "src.adapters.fake_embedding",
        "src.adapters.fastembed_embedding",
        "src.adapters.embedding_factory",
    ],
)
def test_public_and_knowledge_modules_do_not_import_sealed_transitively(
    module_name: str,
) -> None:
    """Import module công khai/knowledge/adapter không kéo theo sealed hay agent1_evaluator."""
    script = (
        "import importlib, sys; "
        f"importlib.import_module({module_name!r}); "
        "assert 'src.schemas.sealed' not in sys.modules; "
        "leaked = [m for m in sys.modules if m.startswith('src.agent1_evaluator')]; "
        "assert not leaked, leaked"
    )
    result = subprocess.run(
        [sys.executable, "-c", script],
        capture_output=True,
        text=True,
        cwd=PROJECT_ROOT,
        check=False,
    )

    assert result.returncode == 0, result.stdout + result.stderr


def test_probing_schemas_exclude_rubric_fields_and_forbid_extra() -> None:
    """ProbingPattern và ProbingTemplate không chứa trường rubric và cấu hình extra='forbid'."""
    from src.schemas.public import ProbingPattern, ProbingTemplate

    for model_cls in (ProbingPattern, ProbingTemplate):
        field_names = set(model_cls.model_fields.keys())
        assert field_names.isdisjoint(FORBIDDEN_RUBRIC_FIELDS)
        assert model_cls.model_config.get("extra") == "forbid"
