"""Unit tests xác minh luật ruff TID251/TID252 bảo vệ ranh giới cô lập rubric."""

import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from src.core.config import PROJECT_ROOT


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
        "src/worker/tasks.py",
        "src/adapters/sealed_store.py",
    ],
)
def test_sealed_rubric_import_allowed_inside_agent1_boundary(relative_path: str) -> None:
    """Cho phép import src.schemas.sealed trong Agent 1, worker và sealed_store."""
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
