"""Unit tests xác minh luật ruff TID251/TID252 và ranh giới cô lập rubric."""

import ast
import json
import shutil
import subprocess
import sys
import types
from pathlib import Path
from typing import Annotated, Any, Literal, Union, get_args, get_origin

import pytest
from pydantic import BaseModel, ConfigDict, Field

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
EXTRA_FORBIDDEN_PUBLIC_FIELDS: frozenset[str] = frozenset(
    {"product_thinking", "criteria", "rubric", "score"}
)
FORBIDDEN_DYNAMIC_IMPORT_SUBSTRINGS: tuple[str, ...] = (
    "schemas.sealed",
    "agent1_evaluator",
    "sealed_store",
    "src.worker",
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
        "src/agent2_interviewer/prompts.py",
        "src/agent2_interviewer/schemas.py",
        "src/interview_flow.py",
        "src/api/routes/sessions.py",
        "src/core/config.py",
        "src/schemas/public.py",
        "src/knowledge/notes_markdown.py",
        "src/ports/embedding.py",
        "src/ports/llm.py",
        "src/adapters/fastembed_embedding.py",
        "src/adapters/fake_llm.py",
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
        "src/agent2_interviewer/interviewer.py",
        "src/agent2_interviewer/prompts.py",
        "src/agent2_interviewer/schemas.py",
        "src/interview_flow.py",
        "src/api/routes/sessions.py",
    ],
)
def test_from_schemas_import_sealed_blocked_outside_agent1(relative_path: str) -> None:
    """Chặn dạng 'from src.schemas import sealed' trong Agent 2, luồng phỏng vấn và API."""
    snippet = "from src.schemas import sealed\n\n_ = sealed\n"
    result = _run_ruff_on_stdin(relative_path, snippet)

    assert result.returncode != 0
    assert "TID251" in result.stdout


@pytest.mark.parametrize(
    "relative_path",
    [
        "src/api/routes/sessions.py",
        "src/agent2_interviewer/interviewer.py",
        "src/agent2_interviewer/prompts.py",
        "src/agent2_interviewer/schemas.py",
        "src/interview_flow.py",
    ],
)
@pytest.mark.parametrize(
    "snippet",
    [
        "import src.adapters.sealed_store as blocked\n\n_ = blocked\n",
        "from src.adapters import sealed_store\n\n_ = sealed_store\n",
    ],
)
def test_sealed_store_adapter_blocked_outside_agent1(
    relative_path: str,
    snippet: str,
) -> None:
    """Chặn import adapter database sealed ngoài vùng Agent 1 bằng TID251."""
    result = _run_ruff_on_stdin(relative_path, snippet)

    assert result.returncode != 0
    assert "TID251" in result.stdout


@pytest.mark.parametrize(
    "relative_path",
    [
        "src/worker/tasks.py",
        "src/agent1_evaluator/planner.py",
    ],
)
def test_sealed_store_adapter_allowed_inside_agent1_boundary(relative_path: str) -> None:
    """Cho phép worker và Agent 1 import src.adapters.sealed_store."""
    snippet = "import src.adapters.sealed_store as sealed_store\n\n_ = sealed_store\n"
    result = _run_ruff_on_stdin(relative_path, snippet)

    assert result.returncode == 0, result.stdout + result.stderr


@pytest.mark.parametrize(
    "relative_path",
    [
        "src/api/routes/sessions.py",
        "src/agent2_interviewer/interviewer.py",
        "src/agent2_interviewer/prompts.py",
        "src/agent2_interviewer/schemas.py",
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
        "tests/test_bank_agent1_leak_guard.py",
        "tests/test_bank_agent1_planner.py",
        "tests/test_bank_agent1_rubric_builder.py",
        "tests/test_bank_agent1_scoring.py",
        "tests/test_bank_agent1_evaluator.py",
        "tests/test_bank_agent1_report.py",
        "tests/test_bank_agent1_evaluate_session.py",
        "tests/test_bank_run_interview.py",
        "tests/test_bank_sealed_store.py",
        "tests/test_bank_db_sealed_store.py",
        "tests/test_bank_worker.py",
        "tests/test_bank_e2e_http.py",
        # CLI dev chạy mô phỏng phỏng vấn bằng FakeLLM (được miễn trừ TID251 trong pyproject.toml).
        "scripts/_fake_interview.py",
        # Eval offline dựng rubric mẫu làm "đáp án" để dò rò rỉ (miễn trừ TID251 trong
        # pyproject.toml; eval/ không vào ảnh Docker).
        "eval/_fixtures.py",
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
        "src.ports.llm",
        "src.adapters.fake_embedding",
        "src.adapters.fake_llm",
        "src.adapters.fastembed_embedding",
        "src.adapters.embedding_factory",
        "src.core.prompt_safety",
        "src.interview_flow",
        "src.agent2_interviewer",
        "src.agent2_interviewer.schemas",
        "src.agent2_interviewer.prompts",
        "src.agent2_interviewer.interviewer",
        "src.schemas.report",
        "src.ports.session_store",
        "src.ports.task_queue",
        "src.adapters.memory_stores",
        "src.adapters.postgres_session_store",
        "src.adapters.postgres_task_queue",
        "src.adapters.postgres_common",
        "src.api.main",
        "src.api.security",
        "src.api.schemas",
    ],
)
def test_public_and_knowledge_modules_do_not_import_sealed_transitively(
    module_name: str,
) -> None:
    """Import module công khai/knowledge/adapter/API không kéo theo sealed, agent1 hay worker."""
    script = (
        "import importlib, sys; "
        f"importlib.import_module({module_name!r}); "
        "assert 'src.schemas.sealed' not in sys.modules; "
        "prefixes = ('src.agent1_evaluator', 'src.worker', 'src.adapters.sealed_store'); "
        "leaked = [m for m in sys.modules "
        "if any(m == p or m.startswith(p + '.') for p in prefixes)]; "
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


def _iter_nested_models(annotation: Any) -> list[type[BaseModel]]:
    """Trích các lớp BaseModel từ type annotation (mở list, dict, tuple, set, Union, Annotated)."""
    if isinstance(annotation, type) and issubclass(annotation, BaseModel):
        return [annotation]

    origin = get_origin(annotation)
    if origin is None or origin is Literal:
        return []
    if origin is Annotated:
        args = get_args(annotation)
        return _iter_nested_models(args[0]) if args else []
    if origin in (list, dict, tuple, set, frozenset, Union, types.UnionType):
        found: list[type[BaseModel]] = []
        for arg in get_args(annotation):
            found.extend(_iter_nested_models(arg))
        return found
    return []


def _find_model_isolation_violations(root_model: type[BaseModel]) -> list[str]:
    """Duyệt đệ quy model con: tìm rò rỉ module sealed, tên trường cấm hoặc thiếu extra."""
    all_forbidden_fields = FORBIDDEN_RUBRIC_FIELDS | EXTRA_FORBIDDEN_PUBLIC_FIELDS
    violations: list[str] = []
    visited: set[type[BaseModel]] = set()
    stack: list[type[BaseModel]] = [root_model]

    while stack:
        current = stack.pop()
        if current in visited:
            continue
        visited.add(current)

        if current.__module__ == "src.schemas.sealed" or current.__module__.startswith(
            "src.schemas.sealed."
        ):
            violations.append(f"{current.__name__}: thuộc module {current.__module__}")

        if current.model_config.get("extra") != "forbid":
            violations.append(f"{current.__name__}: thiếu extra='forbid'")

        for field_name, field_info in current.model_fields.items():
            if field_name in all_forbidden_fields:
                violations.append(f"{current.__name__}.{field_name}: trùng tên trường bị cấm")
            for nested_cls in _iter_nested_models(field_info.annotation):
                if nested_cls not in visited:
                    stack.append(nested_cls)

    return violations


def test_agent2_public_models_recursively_isolated_from_sealed() -> None:
    """Duyệt đệ quy state/plan/transcript Agent 2: không kiểu sealed, trường cấm hay thiếu extra."""
    from src.agent2_interviewer.schemas import ForcedQuestion, InterviewerDecision
    from src.schemas.public import (
        IsolatedInterviewSessionState,
        PublicInterviewPlan,
        Transcript,
    )

    for model_cls in (
        IsolatedInterviewSessionState,
        PublicInterviewPlan,
        Transcript,
        InterviewerDecision,
        ForcedQuestion,
    ):
        assert _find_model_isolation_violations(model_cls) == []


def test_recursive_model_inspector_detects_nested_sealed_forbidden_and_extra() -> None:
    """Kiểm chứng bộ duyệt đệ quy bắt model giả __module__='src.schemas.sealed' lồng bên trong."""

    class _FakeSealedItem(BaseModel):
        model_config = ConfigDict(extra="forbid")
        note: str

    _FakeSealedItem.__module__ = "src.schemas.sealed"

    class _FakeForbiddenFieldItem(BaseModel):
        model_config = ConfigDict(extra="forbid")
        penalty: float

    class _FakePermissiveExtraItem(BaseModel):
        text: str

    class _LeakyWrapper(BaseModel):
        model_config = ConfigDict(extra="forbid")
        nested_list: list[_FakeSealedItem]
        nested_dict: dict[str, _FakeForbiddenFieldItem | None]
        nested_permissive: Annotated[_FakePermissiveExtraItem, Field(description="mẫu")]

    violations = _find_model_isolation_violations(_LeakyWrapper)
    joined = "\n".join(violations)
    assert "src.schemas.sealed" in joined
    assert "penalty" in joined
    assert "extra='forbid'" in joined


def _collect_docstring_constant_ids(tree: ast.AST) -> set[int]:
    """Thu thập id các node ast.Constant là docstring đầu module/class/hàm để tránh báo nhầm."""
    docstring_ids: set[int] = set()
    for node in ast.walk(tree):
        if isinstance(node, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)):
            if not node.body:
                continue
            first_stmt = node.body[0]
            if (
                isinstance(first_stmt, ast.Expr)
                and isinstance(first_stmt.value, ast.Constant)
                and isinstance(first_stmt.value.value, str)
            ):
                docstring_ids.add(id(first_stmt.value))
    return docstring_ids


def _find_forbidden_dynamic_import_strings(source: str, filename: str) -> list[str]:
    """Quét chuỗi hằng AST tìm tham chiếu ẩn tới vùng sealed (trừ docstring)."""
    tree = ast.parse(source, filename=filename)
    docstring_ids = _collect_docstring_constant_ids(tree)
    findings: list[str] = []

    for node in ast.walk(tree):
        if (
            isinstance(node, ast.Constant)
            and isinstance(node.value, str)
            and id(node) not in docstring_ids
        ):
            for forbidden_sub in FORBIDDEN_DYNAMIC_IMPORT_SUBSTRINGS:
                if forbidden_sub in node.value:
                    findings.append(f"{filename}:{node.lineno} chứa '{forbidden_sub}'")
    return findings


def test_no_dynamic_import_strings_referencing_sealed_in_agent2_api_flow() -> None:
    """Agent 2, API và interview_flow không chứa chuỗi hằng trỏ tới sealed hay agent1_evaluator."""
    targets: list[Path] = []
    for folder_name in ("agent2_interviewer", "api"):
        folder_path = PROJECT_ROOT / "src" / folder_name
        if folder_path.exists():
            targets.extend(sorted(folder_path.rglob("*.py")))

    flow_path = PROJECT_ROOT / "src" / "interview_flow.py"
    if flow_path.exists():
        targets.append(flow_path)

    findings: list[str] = []
    for py_file in targets:
        rel = py_file.relative_to(PROJECT_ROOT).as_posix()
        findings.extend(
            _find_forbidden_dynamic_import_strings(py_file.read_text(encoding="utf-8"), rel)
        )

    assert findings == [], f"Phát hiện chuỗi tham chiếu vùng niêm phong: {findings}"


def test_dynamic_import_string_scanner_catches_importlib_and_dunder_import() -> None:
    """Bộ quét AST phát hiện importlib/__import__/chuỗi gán và bỏ qua docstring."""
    safe_source = '''"""Module tuyệt đối không dùng src.schemas.sealed hay agent1_evaluator."""

def hello() -> str:
    """Nhắc tên src.adapters.sealed_store trong docstring vẫn an toàn."""
    return "ok"
'''
    assert _find_forbidden_dynamic_import_strings(safe_source, "safe.py") == []

    unsafe_source = """import importlib

m1 = importlib.import_module("src.schemas.sealed")
m2 = __import__("src.agent1_evaluator.retriever")
target = "src.adapters.sealed_store"
"""
    findings = _find_forbidden_dynamic_import_strings(unsafe_source, "unsafe.py")
    assert len(findings) == 3


def test_agent2_json_schemas_exclude_rubric_keywords() -> None:
    """JSON schema PublicInterviewPlan, IsolatedInterviewSessionState không có từ khóa rubric."""
    from src.schemas.public import IsolatedInterviewSessionState, PublicInterviewPlan

    rubric_keywords = (
        "must_have_keys",
        "common_misconceptions_traps",
        "core_technical_truth",
        "red_flags",
        "penalty",
    )
    for model_cls in (PublicInterviewPlan, IsolatedInterviewSessionState):
        dumped_schema = json.dumps(model_cls.model_json_schema(), ensure_ascii=False)
        for keyword in rubric_keywords:
            assert keyword not in dumped_schema


def _collect_dict_keys(obj: object) -> set[str]:
    """Thu thập toàn bộ khóa dict lồng nhau trong cấu trúc JSON đã serialize."""
    keys: set[str] = set()
    if isinstance(obj, dict):
        for k, v in obj.items():
            keys.add(str(k))
            keys.update(_collect_dict_keys(v))
    elif isinstance(obj, list):
        for item in obj:
            keys.update(_collect_dict_keys(item))
    return keys


def test_agent2_serialized_payload_contains_no_rubric_fields() -> None:
    """Payload JSON của PublicInterviewPlan và IsolatedInterviewSessionState sạch trường rubric."""
    from src.schemas.public import (
        IsolatedInterviewSessionState,
        JdRequirement,
        PublicInterviewPlan,
        StageGoal,
        StagePlan,
        TopicPublic,
    )

    plan = PublicInterviewPlan(
        technical_language="vi",
        jd_requirements=[
            JdRequirement(
                id="R1",
                summary="Nắm chắc phân tách tập huấn luyện và kiểm thử.",
                evidence="Có kiến thức phòng tránh rò rỉ dữ liệu.",
                topic="ML_Fundamentals",
                difficulty_tier="fundamental",
                importance="must",
            )
        ],
        stage_plan=StagePlan(
            goals=[
                StageGoal(
                    stage="intro_project",
                    objective="Giới thiệu bản thân và dự án.",
                    seed_question="Could you introduce yourself and your project?",
                ),
                StageGoal(
                    stage="project_deep_dive",
                    objective="Đào sâu thiết kế dữ liệu dự án.",
                ),
                StageGoal(
                    stage="skills",
                    objective="Kiểm tra kỹ năng khai báo.",
                    seed_question="Bạn xử lý mất cân bằng dữ liệu với PyTorch thế nào?",
                ),
                StageGoal(
                    stage="technical",
                    objective="Kiểm tra kiến thức nền tảng.",
                ),
                StageGoal(
                    stage="jd_gap",
                    objective="Hỏi bổ sung yêu cầu JD còn thiếu.",
                ),
                StageGoal(
                    stage="scenario",
                    objective="Kiểm tra xử lý tình huống.",
                    seed_question="Khi mô hình bị lệch dữ liệu trên production, bạn làm gì?",
                ),
            ],
            projects=["Pipeline phân loại văn bản dùng PyTorch."],
            skills=["PyTorch"],
        ),
        topics=[
            TopicPublic(
                topic_id="T1",
                name="Phòng tránh rò rỉ dữ liệu",
                stage="technical",
                difficulty_tier="fundamental",
                jd_requirement_ids=["R1"],
                seed_question="Rò rỉ dữ liệu trong tiền xử lý là gì?",
                probe_hints=["Hỏi thêm về quy trình chuẩn hóa tập dữ liệu."],
            )
        ],
        glossary=["PyTorch"],
    )
    state = IsolatedInterviewSessionState.from_plan("sess_iso_01", plan)

    forbidden = FORBIDDEN_RUBRIC_FIELDS | EXTRA_FORBIDDEN_PUBLIC_FIELDS
    for payload_obj in (plan, state):
        keys = _collect_dict_keys(payload_obj.model_dump(mode="json"))
        assert keys.isdisjoint(forbidden)
        raw_json = payload_obj.model_dump_json()
        for rubric_key in (
            "must_have_keys",
            "common_misconceptions_traps",
            "core_technical_truth",
            "red_flags",
        ):
            assert rubric_key not in raw_json


@pytest.mark.parametrize(
    "relative_path",
    [
        "src/agent2_interviewer/interviewer.py",
        "src/agent2_interviewer/prompts.py",
        "src/agent2_interviewer/schemas.py",
        "src/interview_flow.py",
        "src/api/routes/sessions.py",
        "src/schemas/public.py",
        "src/ports/llm.py",
        "src/adapters/fake_llm.py",
    ],
)
@pytest.mark.parametrize(
    "snippet",
    [
        "import src.worker as blocked\n\n_ = blocked\n",
        "import src.worker.tasks as blocked\n\n_ = blocked\n",
        "from src import worker\n\n_ = worker\n",
        "from src.worker import tasks\n\n_ = tasks\n",
        "from src.worker.tasks import run_plan\n\n_ = run_plan\n",
    ],
)
def test_worker_package_blocked_outside_agent1_boundary(
    relative_path: str,
    snippet: str,
) -> None:
    """V4: Chặn import src.worker ngoài vùng Agent 1/worker bằng TID251."""
    result = _run_ruff_on_stdin(relative_path, snippet)

    assert result.returncode != 0
    assert "TID251" in result.stdout


@pytest.mark.parametrize(
    "relative_path",
    [
        "src/worker/app.py",
        "src/agent1_evaluator/planner.py",
    ],
)
def test_worker_package_allowed_inside_agent1_boundary(relative_path: str) -> None:
    """V4: Cho phép src/worker và src/agent1_evaluator import src.worker."""
    snippet = "import src.worker.tasks as worker_tasks\n\n_ = worker_tasks\n"
    result = _run_ruff_on_stdin(relative_path, snippet)

    assert result.returncode == 0, result.stdout + result.stderr


def _imports_report_module(file_path: Path) -> bool:
    """Kiểm tra bằng AST xem file Python có import src.schemas.report hay không."""
    tree = ast.parse(file_path.read_text(encoding="utf-8"), filename=str(file_path))
    for node in ast.walk(tree):
        if isinstance(node, ast.Import) and any(
            alias.name == "src.schemas.report" or alias.name.startswith("src.schemas.report.")
            for alias in node.names
        ):
            return True
        if isinstance(node, ast.ImportFrom):
            module = node.module or ""
            if module == "src.schemas.report" or module.startswith("src.schemas.report."):
                return True
            if module == "src.schemas" and any(alias.name == "report" for alias in node.names):
                return True
    return False


def test_agent2_and_interview_flow_do_not_import_report_schema() -> None:
    """Agent 2 và interview_flow tuyệt đối không được import src.schemas.report."""
    targets: list[Path] = []
    agent2_dir = PROJECT_ROOT / "src" / "agent2_interviewer"
    if agent2_dir.exists():
        targets.extend(sorted(agent2_dir.rglob("*.py")))
    flow_path = PROJECT_ROOT / "src" / "interview_flow.py"
    if flow_path.exists():
        targets.append(flow_path)

    offenders = [
        py_file.relative_to(PROJECT_ROOT).as_posix()
        for py_file in targets
        if _imports_report_module(py_file)
    ]
    assert offenders == [], f"Phát hiện import src.schemas.report trong Agent 2/flow: {offenders}"
