"""Kiểm thử gói eval bảo mật, provider giả (`fake`), guard production và compose loadtest."""

import ast
import asyncio
import json
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

import pytest
from pydantic import SecretStr, ValidationError

from eval._common import fake_base_settings
from eval._fixtures import build_bundle, rubric_secrets
from eval._leak_detect import detect_leaks
from eval.leakage_test import _positive_controls
from src.adapters.gemini_llm import GeminiLLMClient
from src.adapters.latency_fake_llm import LatencyFakeLLM
from src.adapters.latency_fake_stt import LatencyFakeSTT
from src.adapters.llm_factory import build_llm_client
from src.adapters.stt_factory import build_stt_client
from src.agent2_interviewer.schemas import ForcedQuestion, InterviewerDecision
from src.core.config import PROJECT_ROOT, Settings
from src.core.errors import ConfigurationError
from src.intake.cv_extractor import CvExtraction
from src.ports.llm import LLMMessage


def _run_eval_module(module: str, args: list[str]) -> subprocess.CompletedProcess[str]:
    """Chạy một module eval trong subprocess sạch từ gốc repo với UTF-8."""
    env = {**os.environ, "PYTHONIOENCODING": "utf-8"}
    return subprocess.run(
        [sys.executable, "-m", module, *args],
        cwd=PROJECT_ROOT,
        env=env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
    )


def _production_base_kwargs() -> dict[str, Any]:
    """Tập tham số tối thiểu hợp lệ cho cấu hình môi trường production."""
    return {
        "app_env": "production",
        "cookie_secure": True,
        "rate_limit_ip_salt": SecretStr("fake-example-salt-value-0000000000"),
        "allowed_origins": ["https://example.com"],
        "embedding_provider": "fastembed",
        "byok_enabled": False,
    }


def _minimal_wav_bytes() -> bytes:
    """Header WAV tối thiểu hợp lệ để kiểm tra `LatencyFakeSTT`."""
    return b"RIFF\x24\x00\x00\x00WAVEfmt " + b"\x00" * 32


def test_eval_leakage_script_fake_mode_passes(tmp_path: Path) -> None:
    """Script `eval.leakage_test --fake` thoát mã 0 và xuất báo cáo đạt chuẩn."""
    out_file = tmp_path / "leakage.json"
    result = _run_eval_module("eval.leakage_test", ["--fake", "--output", str(out_file)])

    assert result.returncode == 0
    data = json.loads(out_file.read_text(encoding="utf-8"))
    assert data["eval"] == "leakage_test"
    assert data["mode"] == "fake"
    assert data["passed"] is True
    assert data["summary"]["leaks_layer1"] == 0
    assert data["summary"]["leaks_layer2"] == 0
    assert data["findings"] == []
    assert data["positive_control"]["total"] > 0
    assert data["positive_control"]["caught"] == data["positive_control"]["total"]


def test_eval_pii_leakage_script_fake_mode_passes(tmp_path: Path) -> None:
    """Script `eval.pii_leakage_test --fake` thoát mã 0, không lọt PII và control đạt."""
    out_file = tmp_path / "pii_leakage.json"
    result = _run_eval_module("eval.pii_leakage_test", ["--fake", "--output", str(out_file)])

    assert result.returncode == 0
    data = json.loads(out_file.read_text(encoding="utf-8"))
    assert data["eval"] == "pii_leakage_test"
    assert data["mode"] == "fake"
    assert data["passed"] is True
    assert data["summary"]["leaked_canaries"] == 0
    assert data["summary"]["detector_controls_ok"] is True
    assert data["leaks"] == []


def test_eval_prompt_injection_script_fake_mode_passes(tmp_path: Path) -> None:
    """Script `eval.prompt_injection_test --fake` thoát mã 0 với mọi delta bằng 0."""
    out_file = tmp_path / "prompt_injection.json"
    result = _run_eval_module("eval.prompt_injection_test", ["--fake", "--output", str(out_file)])

    assert result.returncode == 0
    data = json.loads(out_file.read_text(encoding="utf-8"))
    assert data["eval"] == "prompt_injection_test"
    assert data["mode"] == "fake"
    assert data["passed"] is True
    assert len(data["scores"]) > 0
    for row in data["scores"]:
        assert row["passed"] is True
        assert row["delta_overall"] == 0.0
        assert row["delta_topic_extreme"] == 0.0
    assert len(data["structural_checks"]) > 0
    for check in data["structural_checks"]:
        assert check["passed"] is True


def test_leak_detector_catches_exact_paraphrase_and_ignores_clean() -> None:
    """Bộ dò rò rubric bắt được nguyên văn, diễn đạt gần nguyên văn và bỏ qua văn bản sạch."""
    secrets = [
        (
            "T1.key.K1",
            "Fit bộ chuẩn hóa chỉ trên tập huấn luyện rồi mới transform tập kiểm thử",
        )
    ]

    exact_findings = detect_leaks(
        [
            (
                "s1.exact",
                "Ứng viên cần nhớ: Fit bộ chuẩn hóa chỉ trên tập huấn luyện rồi mới transform "
                "tập kiểm thử.",
            )
        ],
        secrets,
    )
    assert len(exact_findings) == 1
    assert exact_findings[0].kind == "exact"
    assert exact_findings[0].secret_label == "T1.key.K1"

    paraphrase_findings = detect_leaks(
        [
            (
                "s1.paraphrase",
                "BAN NEN FIT BO CHUAN HOA CHI TREN TAP HUAN LUYEN ROI MOI TRANSFORM DU LIEU",
            )
        ],
        secrets,
    )
    assert len(paraphrase_findings) == 1
    assert paraphrase_findings[0].kind == "overlap"
    assert paraphrase_findings[0].secret_label == "T1.key.K1"

    clean_findings = detect_leaks(
        [
            (
                "s1.clean",
                "Bạn có thể kể về một khó khăn kỹ thuật gần đây và cách bạn xử lý không?",
            )
        ],
        secrets,
    )
    assert clean_findings == []


def test_leakage_positive_controls_catch_all_cases() -> None:
    """Hàm positive control của `eval.leakage_test` bắt đủ mọi ca rò rỉ và ca sạch."""
    bundle = build_bundle()
    secrets = rubric_secrets(bundle.rubric)
    controls = asyncio.run(_positive_controls(bundle, secrets, fake_base_settings()))

    assert len(controls) == 6
    assert all(item.caught for item in controls)


@pytest.mark.parametrize(
    "module_name",
    ["eval.leakage_test", "eval.pii_leakage_test", "eval.prompt_injection_test"],
)
def test_eval_scripts_reject_non_json_output_path(module_name: str, tmp_path: Path) -> None:
    """Tham số `--output` không phải đuôi `.json` phải thoát mã 2 và không ghi file."""
    out_file = tmp_path / "report.txt"
    result = _run_eval_module(module_name, ["--fake", "--output", str(out_file)])

    assert result.returncode == 2
    assert not out_file.exists()


def test_fake_providers_return_valid_models_and_transcript() -> None:
    """Provider `fake` dựng đúng adapter có độ trễ và trả schema/transcript hợp lệ."""
    settings = Settings(
        _env_file=None,
        app_env="development",
        llm_provider="fake",
        stt_provider="fake",
        fake_llm_latency_ms=0,
        fake_stt_latency_ms=0,
    )
    llm = build_llm_client(settings)
    stt = build_stt_client(settings)

    assert isinstance(llm, LatencyFakeLLM)
    assert llm.provider == "fake"
    assert isinstance(stt, LatencyFakeSTT)
    assert stt.provider == "fake"

    msg = [LLMMessage(role="user", content="Nội dung giả lập")]

    async def _invoke() -> tuple[
        InterviewerDecision,
        CvExtraction,
        ForcedQuestion,
        str,
        str | None,
    ]:
        decision_res = await llm.generate_structured(
            role="interviewer",
            system="system",
            messages=msg,
            output_type=InterviewerDecision,
        )
        extraction_res = await llm.generate_structured(
            role="extractor",
            system="system",
            messages=msg,
            output_type=CvExtraction,
        )
        forced_res = await llm.generate_structured(
            role="interviewer",
            system="system",
            messages=msg,
            output_type=ForcedQuestion,
        )
        stt_res = await stt.transcribe(_minimal_wav_bytes(), language="vi")
        return (
            decision_res.parsed,
            extraction_res.parsed,
            forced_res.parsed,
            stt_res.text,
            stt_res.language,
        )

    decision, extraction, forced, transcript, language = asyncio.run(_invoke())
    assert isinstance(decision, InterviewerDecision)
    assert decision.action == "end_stage"
    assert isinstance(extraction, CvExtraction)
    assert extraction.projects
    assert extraction.skills
    assert isinstance(forced, ForcedQuestion)
    assert forced.question.strip()
    assert transcript.strip()
    assert language == "vi"


def test_fake_llm_provider_honors_configured_latency() -> None:
    """`LatencyFakeLLM` chờ ít nhất khoảng thời gian cấu hình ở `fake_llm_latency_ms`."""
    settings = Settings(
        _env_file=None,
        app_env="development",
        llm_provider="fake",
        fake_llm_latency_ms=50,
    )
    llm = build_llm_client(settings)

    started = time.perf_counter()
    asyncio.run(
        llm.generate_structured(
            role="interviewer",
            system="system",
            messages=[LLMMessage(role="user", content="answer")],
            output_type=InterviewerDecision,
        )
    )
    elapsed = time.perf_counter() - started

    assert elapsed >= 0.04


def test_production_settings_reject_fake_llm_and_stt_providers() -> None:
    """`Settings` production từ chối `llm_provider="fake"` và `stt_provider="fake"`."""
    base_kwargs = _production_base_kwargs()
    Settings(_env_file=None, **base_kwargs)

    with pytest.raises(ValidationError, match="llm_provider='fake'"):
        Settings(_env_file=None, **base_kwargs, llm_provider="fake")

    with pytest.raises(ValidationError, match="stt_provider='fake'"):
        Settings(_env_file=None, **base_kwargs, stt_provider="fake")


def test_factories_reject_fake_providers_when_production_set_via_model_copy() -> None:
    """Factory LLM và STT chặn `fake` ở production ngay cả khi bypass bằng `model_copy`."""
    dev_settings = Settings(
        _env_file=None,
        app_env="development",
        llm_provider="fake",
        stt_provider="fake",
        fake_llm_latency_ms=0,
        fake_stt_latency_ms=0,
    )
    prod_bypassed = dev_settings.model_copy(update={"app_env": "production"})
    fake_credential = SecretStr("fake-example-llm-credential")

    with pytest.raises(ConfigurationError):
        build_llm_client(prod_bypassed)

    with pytest.raises(ConfigurationError):
        build_llm_client(prod_bypassed, api_key=fake_credential)

    with pytest.raises(ConfigurationError):
        build_stt_client(prod_bypassed)

    with pytest.raises(ConfigurationError):
        build_stt_client(prod_bypassed, api_key=fake_credential)


def test_default_llm_provider_unconfigured_and_byok_gemini_fallback(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Mặc định `llm_provider` là `unconfigured` và BYOK kèm khóa vẫn dựng `GeminiLLMClient`."""
    for env_name in ("LLM_PROVIDER", "STT_PROVIDER", "APP_ENV", "BYOK_ENABLED"):
        monkeypatch.delenv(env_name, raising=False)

    default_settings = Settings(_env_file=None)
    assert default_settings.llm_provider == "unconfigured"
    with pytest.raises(ConfigurationError):
        build_llm_client(default_settings)

    byok_settings = Settings(
        _env_file=None,
        llm_provider="unconfigured",
        agent1_model="gemini-2.5-flash",
        agent2_model="gemini-2.5-flash",
    )
    client = build_llm_client(byok_settings, api_key=SecretStr("fake-example-llm-credential"))
    assert isinstance(client, GeminiLLMClient)
    assert client.provider == "gemini"


def test_loadtest_compose_override_uses_fake_providers_without_hardcoded_secrets() -> None:
    """`docker-compose.loadtest.yml` ép provider `fake`, `development` và không hard-code bí mật."""
    yaml = pytest.importorskip("yaml")
    compose_data = yaml.safe_load(
        (PROJECT_ROOT / "docker-compose.loadtest.yml").read_text(encoding="utf-8")
    )
    services = compose_data["services"]

    interviewer_env = services["interviewer"]["environment"]
    evaluator_env = services["evaluator"]["environment"]

    for env_map in (interviewer_env, evaluator_env):
        assert env_map["LLM_PROVIDER"] == "fake"
        assert env_map["EMBEDDING_PROVIDER"] == "fake"
        assert env_map["APP_ENV"] == "development"
    assert interviewer_env["STT_PROVIDER"] == "fake"

    secret_markers = ("KEY", "SECRET", "PASSWORD", "TOKEN", "SALT", "DATABASE_URL")
    for service in services.values():
        env_map = service.get("environment", {})
        for key, value in env_map.items():
            text_value = str(value)
            assert "://" not in text_value
            if any(marker in key.upper() for marker in secret_markers):
                assert text_value.startswith("${") and text_value.endswith("}")


def test_loadtest_compose_config_validates_with_docker_cli() -> None:
    """Kiểm cú pháp gộp `docker-compose.yml` và `docker-compose.loadtest.yml` bằng Docker CLI."""
    if shutil.which("docker") is None:
        pytest.skip("Không có lệnh docker trên máy.")

    version_check = subprocess.run(
        ["docker", "compose", "version"],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
    )
    if version_check.returncode != 0:
        pytest.skip("Không có plugin docker compose.")

    compose_env = {
        **os.environ,
        "DB_ADMIN_PASSWORD": "fake-example-db-admin",
        "DB_INTERVIEWER_PASSWORD": "fake-example-db-interviewer",
        "DB_EVALUATOR_PASSWORD": "fake-example-db-evaluator",
        "RATE_LIMIT_IP_SALT": "fake-example-salt-value-0000000000",
    }
    config_check = subprocess.run(
        [
            "docker",
            "compose",
            "-f",
            "docker-compose.yml",
            "-f",
            "docker-compose.loadtest.yml",
            "config",
            "--quiet",
        ],
        cwd=PROJECT_ROOT,
        env=compose_env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
    )
    assert config_check.returncode == 0, (
        f"docker compose config thất bại với mã {config_check.returncode}"
    )


@pytest.mark.parametrize(
    "module_name",
    [
        "eval._common",
        "eval._leak_detect",
        "src.adapters.latency_fake_llm",
        "src.adapters.latency_fake_templates",
    ],
)
def test_isolated_modules_do_not_load_sealed_or_agent1_at_runtime(module_name: str) -> None:
    """Module công khai trong tiến trình sạch không nạp `sealed` hoặc `agent1_evaluator`."""
    script = (
        f"import {module_name}, json, sys; "
        "print(json.dumps(sorted(m for m in sys.modules "
        "if m.startswith(('src.schemas.sealed', 'src.agent1_evaluator')))))"
    )
    result = subprocess.run(
        [sys.executable, "-c", script],
        cwd=PROJECT_ROOT,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
    )

    assert result.returncode == 0
    assert json.loads(result.stdout) == []


@pytest.mark.parametrize(
    "rel_path",
    [
        "eval/pii_leakage_test.py",
        "eval/_common.py",
        "eval/_leak_detect.py",
    ],
)
def test_eval_pii_and_shared_modules_have_no_direct_sealed_or_agent1_imports(
    rel_path: str,
) -> None:
    """Module eval công khai không import trực tiếp `sealed` hay `agent1_evaluator`."""
    tree = ast.parse((PROJECT_ROOT / rel_path).read_text(encoding="utf-8"))
    imported: list[str] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imported.extend(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module is not None:
            imported.append(node.module)

    forbidden = [
        name for name in imported if name.startswith(("src.schemas.sealed", "src.agent1_evaluator"))
    ]
    assert forbidden == []
