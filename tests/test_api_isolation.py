"""Kiểm thử ranh giới cô lập của dịch vụ API, OpenAPI schema và model phản hồi."""

from __future__ import annotations

import json
import subprocess
import sys
from typing import Any

import pytest

pytest.importorskip("fastapi")
pytest.importorskip("httpx")

from fastapi.routing import APIRoute  # noqa: E402
from pydantic import BaseModel, SecretStr  # noqa: E402
from tests.test_rubric_isolation import (  # noqa: E402
    EXTRA_FORBIDDEN_PUBLIC_FIELDS,
    FORBIDDEN_RUBRIC_FIELDS,
    _find_model_isolation_violations,
)
from tests.test_store_contract import BASE_NOW, DEFAULT_TTL  # noqa: E402

import src.api.schemas as api_schemas  # noqa: E402
from src.adapters.fake_llm import FakeLLM  # noqa: E402
from src.adapters.memory_stores import InMemorySessionStore, InMemoryTaskQueue  # noqa: E402
from src.agent2_interviewer.interviewer import Interviewer  # noqa: E402
from src.api.deps import ApiDeps  # noqa: E402
from src.api.main import create_app  # noqa: E402
from src.core.config import PROJECT_ROOT, Settings  # noqa: E402
from src.interview_flow import FlowLimits  # noqa: E402

_REPORT_SCHEMA_NAMES: frozenset[str] = frozenset(
    {
        "EvaluationReport",
        "GroupScore",
        "JdMatchEntry",
        "ProductThinkingCriterionResult",
        "ProductThinkingReport",
        "ReportVersions",
        "StarRewrite",
        "StyleReport",
        "TopicReport",
        "TrapNote",
    }
)


def _build_dev_app() -> Any:
    """Dựng app ở chế độ development để bật OpenAPI kiểm tra schema."""
    cfg = Settings(
        _env_file=None,
        app_env="development",
        allowed_origins=["http://localhost:8080"],
        cookie_secure=False,
        rate_limit_ip_salt=SecretStr("x" * 16),
        embedding_provider="fake",
    )
    queue = InMemoryTaskQueue(max_attempts=3)
    store = InMemorySessionStore(queue, job_ttl=DEFAULT_TTL)
    llm = FakeLLM()
    deps = ApiDeps(
        settings=cfg,
        sessions=store,
        llm=llm,
        stt=None,
        interviewer=Interviewer(llm, limits=FlowLimits.from_settings(cfg), settings=cfg),
        clock=lambda: BASE_NOW,
    )
    return create_app(deps)


def test_importing_api_main_does_not_pull_sealed_agent1_or_worker() -> None:
    """Import src.api.main không được kéo theo sealed, agent1_evaluator, worker hay sealed_store."""
    script = (
        "import importlib, sys; "
        "importlib.import_module('src.api.main'); "
        "forbidden = ('src.schemas.sealed', 'src.agent1_evaluator', "
        "'src.worker', 'src.adapters.sealed_store'); "
        "leaked = [m for m in sys.modules "
        "if any(m == p or m.startswith(p + '.') for p in forbidden)]; "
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


def test_openapi_excludes_rubric_fields() -> None:
    """OpenAPI JSON không lộ trường rubric bị cấm ở bất kỳ schema không phải báo cáo nào."""
    app = _build_dev_app()
    spec = app.openapi()
    dumped = json.dumps(spec, ensure_ascii=False)

    for forbidden_keyword in (
        "must_have_keys",
        "common_misconceptions_traps",
        "core_technical_truth",
        "red_flags",
    ):
        assert forbidden_keyword not in dumped

    forbidden_props = FORBIDDEN_RUBRIC_FIELDS | EXTRA_FORBIDDEN_PUBLIC_FIELDS
    schemas = spec.get("components", {}).get("schemas", {})
    assert schemas, "OpenAPI phải sinh components.schemas."
    for schema_name, schema_def in schemas.items():
        if schema_name in _REPORT_SCHEMA_NAMES:
            continue
        props = set(schema_def.get("properties", {}).keys())
        overlap = props & forbidden_props
        assert overlap == set(), f"Schema {schema_name} chứa khóa bị cấm: {overlap}"


def test_all_api_routes_have_response_model() -> None:
    """Mọi route /api/** phải khai báo tường minh response_model."""
    app = _build_dev_app()
    api_routes = [
        route
        for route in app.routes
        if isinstance(route, APIRoute) and route.path.startswith("/api/")
    ]
    assert api_routes, "Phải có ít nhất một route /api/**."
    for route in api_routes:
        assert route.response_model is not None, f"Route {route.path} thiếu response_model."


def test_api_schema_models_forbid_extra_and_pass_isolation_check() -> None:
    """Mọi model trong src.api.schemas phải có extra='forbid' và không chứa trường rubric."""
    expected_models = {
        "QuestionView",
        "SessionView",
        "CreateSessionResponse",
        "AnswerTextRequest",
        "AnswerResponse",
        "StatusResponse",
        "FeedbackRequest",
        "ErrorBody",
        "ErrorResponse",
    }
    found_models: dict[str, type[BaseModel]] = {}
    for attr_name in vars(api_schemas):
        obj = getattr(api_schemas, attr_name)
        if (
            isinstance(obj, type)
            and issubclass(obj, BaseModel)
            and obj is not BaseModel
            and obj.__module__ == api_schemas.__name__
        ):
            found_models[attr_name] = obj

    assert expected_models.issubset(set(found_models))
    for model_name, model_cls in found_models.items():
        violations = _find_model_isolation_violations(model_cls)
        assert violations == [], f"{model_name} vi phạm cô lập: {violations}"
