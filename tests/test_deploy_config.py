"""Kiểm tĩnh cấu hình đóng gói và triển khai local (Dockerfile, Compose, .env.example)."""

from __future__ import annotations

import fnmatch
import json
import re
import shlex
import shutil
import subprocess
from pathlib import Path
from typing import Any

import pytest

from src.core.config import PROJECT_ROOT, Settings

COMPOSE_PATH = PROJECT_ROOT / "docker-compose.yml"
DEV_COMPOSE_PATH = PROJECT_ROOT / "docker-compose.dev.yml"
DOCKERFILE_PATH = PROJECT_ROOT / "Dockerfile"
DOCKERIGNORE_PATH = PROJECT_ROOT / ".dockerignore"
ENV_EXAMPLE_PATH = PROJECT_ROOT / ".env.example"
GITATTRIBUTES_PATH = PROJECT_ROOT / ".gitattributes"
CI_WORKFLOW_PATH = PROJECT_ROOT / ".github" / "workflows" / "ci.yml"

INTERVIEW_RULE_ENV_KEYS: tuple[str, ...] = (
    "DEFAULT_TECHNICAL_LANGUAGE",
    "MAX_PROBES_PER_QUESTION",
    "MAX_MAIN_QUESTIONS",
    "INTERVIEW_TIME_LIMIT_MINUTES",
    "STAGE_BUDGET_INTRO_PROJECT",
    "STAGE_BUDGET_PROJECT_DEEP_DIVE",
    "STAGE_BUDGET_SKILLS",
    "STAGE_BUDGET_TECHNICAL",
    "STAGE_BUDGET_JD_GAP",
    "STAGE_BUDGET_SCENARIO",
    "SESSION_TTL_HOURS",
)

EXCLUDED_WALK_DIRS: frozenset[str] = frozenset(
    {".venv", ".git", "data", "node_modules", "__pycache__"}
)

P1_P2_SETTINGS_FIELDS: frozenset[str] = frozenset(
    {
        # P1
        "db_pool_min_size",
        "db_pool_max_size",
        "worker_max_attempts",
        "migration_interview_database_url",
        "migration_sealed_database_url",
        # P2
        "allowed_origins",
        "cookie_secure",
        "rate_limit_ip_salt",
        "trusted_proxy_hops",
        "bot_check_enabled",
        "sessions_per_ip_per_hour",
        "answer_min_interval_seconds",
        "answer_grace_seconds",
        "default_max_active_sessions",
        "waiting_room_activity_minutes",
        "runtime_config_cache_seconds",
        "request_body_max_bytes",
        "feedback_ttl_days",
        "worker_concurrency",
        "worker_poll_seconds",
        "worker_backoff_base_seconds",
        "worker_job_stale_seconds",
        "purge_interval_seconds",
    }
)

# Các ngưỡng nội bộ có sẵn trước P1, không khai báo trong .env.example.
INTERNAL_SETTINGS_PREFIXES: tuple[str, ...] = (
    "rag_section_",
    "rag_dedup_",
    "planner_",
    "evaluator_",
    "report_",
    "leak_",
)

PURE_VAR_REF_RE = re.compile(r"^\$\{[A-Za-z_][A-Za-z0-9_]*(?:(?::\?|\?)[^}]*|(?::-|-))?\}$")
URL_CREDENTIAL_RE = re.compile(r"://([^:/@\s]+):([^@]+)@")
VAR_INTERPOLATION_BRACE_RE = re.compile(r"\$\{([A-Za-z_][A-Za-z0-9_]*)(?:[:?+-][^}]*)?\}")
VAR_INTERPOLATION_SIMPLE_RE = re.compile(r"\$([A-Za-z_][A-Za-z0-9_]*)")
ENV_LINE_RE = re.compile(r"^(?:#\s*)?([A-Za-z_][A-Za-z0-9_]*)=(.*)$")
HOST_PORT_VAR_RE = re.compile(
    r"^127\.0\.0\.1:(?:8000|\$\{[A-Za-z_][A-Za-z0-9_]*:-8000\}):8000(?:/tcp)?$"
)


def _load_compose() -> dict[str, Any]:
    """Đọc và phân tích docker-compose.yml bằng yaml.safe_load."""
    yaml = pytest.importorskip("yaml")
    assert COMPOSE_PATH.is_file(), f"Thiếu file {COMPOSE_PATH}"
    data = yaml.safe_load(COMPOSE_PATH.read_text(encoding="utf-8"))
    assert isinstance(data, dict), "docker-compose.yml phải có root là mapping."
    services = data.get("services")
    assert isinstance(services, dict), "docker-compose.yml phải có mapping services."
    return data


def _normalize_env(raw_env: Any) -> dict[str, str | None]:
    """Chuẩn hóa mục environment của Compose (dict hoặc list) về dict."""
    if raw_env is None:
        return {}
    if isinstance(raw_env, dict):
        return {str(k): (None if v is None else str(v)) for k, v in raw_env.items()}
    if isinstance(raw_env, list):
        result: dict[str, str | None] = {}
        for item in raw_env:
            text = str(item)
            if "=" in text:
                key, val = text.split("=", 1)
                result[key.strip()] = val
            else:
                result[text.strip()] = None
        return result
    raise AssertionError(f"Kiểu environment không hợp lệ: {type(raw_env).__name__}")


def _normalize_volumes(raw_volumes: Any) -> list[tuple[str, str, bool]]:
    """Chuẩn hóa danh sách volumes về (source, target, is_read_only)."""
    if not raw_volumes:
        return []
    if not isinstance(raw_volumes, list):
        raise AssertionError("volumes phải là list.")
    parsed: list[tuple[str, str, bool]] = []
    for entry in raw_volumes:
        if isinstance(entry, dict):
            source = str(entry.get("source", ""))
            target = str(entry.get("target", ""))
            read_only = bool(entry.get("read_only", False))
            parsed.append((source, target, read_only))
        else:
            parts = str(entry).split(":")
            if len(parts) >= 3:
                source = parts[0]
                target = parts[1]
                opts = parts[2].split(",")
                read_only = "ro" in opts
            elif len(parts) == 2:
                source, target = parts[0], parts[1]
                read_only = False
            else:
                source, target, read_only = "", parts[0], False
            parsed.append((source, target, read_only))
    return parsed


def _normalize_tmpfs(raw_tmpfs: Any) -> list[str]:
    """Chuẩn hóa cấu hình tmpfs về danh sách chuỗi đích."""
    if raw_tmpfs is None:
        return []
    if isinstance(raw_tmpfs, str):
        return [raw_tmpfs]
    if isinstance(raw_tmpfs, list):
        return [str(item) for item in raw_tmpfs]
    raise AssertionError(f"Kiểu tmpfs không hợp lệ: {type(raw_tmpfs).__name__}")


def _is_localhost_port(port_entry: Any) -> bool:
    """Kiểm tra một khai báo port có bind duy nhất vào 127.0.0.1 hay không."""
    if isinstance(port_entry, dict):
        return str(port_entry.get("host_ip", "")) == "127.0.0.1"
    return str(port_entry).strip().startswith("127.0.0.1:")


def _is_api_localhost_8000_port(port_entry: Any) -> bool:
    """Kiểm tra khai báo port của interviewer có bind 127.0.0.1:8000->8000 hay không."""
    if isinstance(port_entry, dict):
        host_ip = str(port_entry.get("host_ip", ""))
        published = str(port_entry.get("published", ""))
        target = str(port_entry.get("target", ""))
        return host_ip == "127.0.0.1" and published == "8000" and target == "8000"
    return bool(HOST_PORT_VAR_RE.match(str(port_entry).strip()))


def _extract_vars_from_string(text: str) -> set[str]:
    """Trích tên biến môi trường từ chuỗi nội suy của Docker Compose."""
    # Bỏ qua dấu $$ (escape ký tự $ trong Compose).
    cleaned = text.replace("$$", "")
    found = set(VAR_INTERPOLATION_BRACE_RE.findall(cleaned))
    remainder = VAR_INTERPOLATION_BRACE_RE.sub("", cleaned)
    found.update(VAR_INTERPOLATION_SIMPLE_RE.findall(remainder))
    return found


def _extract_compose_var_refs(compose: dict[str, Any]) -> set[str]:
    """Thu thập toàn bộ tên biến môi trường được tham chiếu trong docker-compose.yml."""
    refs: set[str] = set()

    def _walk(node: Any) -> None:
        if isinstance(node, str):
            refs.update(_extract_vars_from_string(node))
        elif isinstance(node, list):
            for item in node:
                _walk(item)
        elif isinstance(node, dict):
            for val in node.values():
                _walk(val)

    _walk(compose)

    services = compose.get("services", {})
    if isinstance(services, dict):
        for svc in services.values():
            if not isinstance(svc, dict):
                continue
            env_map = _normalize_env(svc.get("environment"))
            for key, val in env_map.items():
                if val is None:
                    refs.add(key)
    return refs


def _strip_inline_comment(value: str) -> str:
    """Loại bỏ comment cuối dòng (# ...) và khoảng trắng thừa trong giá trị env."""
    stripped = value.strip()
    if stripped.startswith("#"):
        return ""
    if " #" in stripped:
        stripped = stripped.split(" #", 1)[0].strip()
    return stripped


def _parse_env_example(path: Path) -> tuple[dict[str, str], set[str]]:
    """Phân tích .env.example thành (biến đang bật, toàn bộ biến có cả dạng comment)."""
    active_vars: dict[str, str] = {}
    all_declared_vars: set[str] = set()
    for raw_line in path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line:
            continue
        match = ENV_LINE_RE.match(line)
        if not match:
            continue
        key, raw_val = match.group(1), match.group(2)
        all_declared_vars.add(key)
        if not line.startswith("#"):
            active_vars[key] = _strip_inline_comment(raw_val)
    return active_vars, all_declared_vars


def _is_secret_env_key(key: str) -> bool:
    """Xác định tên biến có thuộc nhóm mật khẩu, khóa API, khóa mã hóa hoặc salt/secret."""
    upper = key.upper()
    return (
        "PASSWORD" in upper
        or upper.endswith("_API_KEY")
        or upper.endswith("_ENCRYPTION_KEY")
        or upper == "RATE_LIMIT_IP_SALT"
        or upper.endswith("_SECRET")
        or upper.endswith("_TOKEN")
    )


def _parse_dockerfile_instructions(content: str) -> list[tuple[str, str]]:
    """Phân tích Dockerfile thành danh sách (CHỈ_THỊ, đối_số), đã nối dòng backslash."""
    instructions: list[tuple[str, str]] = []
    buffer = ""
    for raw_line in content.splitlines():
        stripped = raw_line.strip()
        if not buffer:
            if not stripped or stripped.startswith("#"):
                continue
            buffer = stripped
        else:
            if stripped.startswith("#"):
                continue
            buffer = f"{buffer} {stripped}".strip()

        if buffer.endswith("\\"):
            buffer = buffer[:-1].rstrip()
            continue

        parts = buffer.split(None, 1)
        instr = parts[0].upper()
        args = parts[1].strip() if len(parts) > 1 else ""
        instructions.append((instr, args))
        buffer = ""

    if buffer:
        parts = buffer.split(None, 1)
        instr = parts[0].upper()
        args = parts[1].strip() if len(parts) > 1 else ""
        instructions.append((instr, args))
    return instructions


def _extract_copy_sources(args: str) -> list[str]:
    """Trích các đường dẫn nguồn từ đối số của COPY hoặc ADD trong Dockerfile."""
    text = args.strip()
    while text.startswith("--"):
        parts = text.split(None, 1)
        if len(parts) < 2:
            return []
        text = parts[1].strip()

    if text.startswith("["):
        tokens = json.loads(text)
        assert isinstance(tokens, list) and len(tokens) >= 2
        return [str(tok) for tok in tokens[:-1]]

    tokens = shlex.split(text)
    if len(tokens) < 2:
        return []
    return tokens[:-1]


def _match_single_dockerignore_pattern(pattern: str, rel_path: str) -> bool:
    """Kiểm tra rel_path (dạng POSIX) có khớp một mẫu .dockerignore hay không."""
    norm_pat = pattern.strip().lstrip("/")
    if norm_pat.endswith("/"):
        norm_pat = norm_pat.rstrip("/")

    rel_posix = rel_path.strip("/")
    parts = rel_posix.split("/")

    if norm_pat == rel_posix:
        return True

    # Khớp theo thư mục cha (ví dụ "data" hoặc ".venv" loại bỏ mọi file bên trong).
    if "/" not in norm_pat and any(fnmatch.fnmatchcase(part, norm_pat) for part in parts):
        return True

    if norm_pat.startswith("**/"):
        sub_pat = norm_pat[3:]
        if fnmatch.fnmatchcase(rel_posix, sub_pat):
            return True
        if "/" not in sub_pat and any(fnmatch.fnmatchcase(part, sub_pat) for part in parts):
            return True
        for i in range(len(parts)):
            suffix = "/".join(parts[i:])
            if fnmatch.fnmatchcase(suffix, sub_pat):
                return True

    if fnmatch.fnmatchcase(rel_posix, norm_pat):
        return True

    # Nếu mẫu trỏ tới thư mục, mọi file nằm dưới nó đều bị khớp.
    for i in range(1, len(parts)):
        prefix = "/".join(parts[:i])
        if fnmatch.fnmatchcase(prefix, norm_pat):
            return True

    return False


def _is_dockerignored(lines: list[str], rel_path: str) -> bool:
    """Đánh giá theo thứ tự từ trên xuống xem rel_path có bị .dockerignore loại trừ không."""
    ignored = False
    for raw_line in lines:
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        is_negation = line.startswith("!")
        pattern = line[1:].strip() if is_negation else line
        if not pattern:
            continue
        if _match_single_dockerignore_pattern(pattern, rel_path):
            ignored = not is_negation
    return ignored


def _iter_repo_shell_scripts(root: Path) -> list[Path]:
    """Duyệt cây thư mục repo lấy các file .sh, bỏ qua thư mục không thuộc mã nguồn."""
    scripts: list[Path] = []
    stack: list[Path] = [root]
    while stack:
        current = stack.pop()
        for entry in current.iterdir():
            if entry.is_dir():
                if entry.name in EXCLUDED_WALK_DIRS:
                    continue
                stack.append(entry)
            elif entry.is_file() and entry.suffix == ".sh":
                scripts.append(entry)
    return sorted(scripts)


def test_compose_has_required_services_with_healthcheck_depends_on_and_read_only() -> None:
    """Compose có đủ postgres/api/worker, healthcheck, depends_on healthy và read_only."""
    compose = _load_compose()
    services = compose["services"]

    for name in ("postgres", "interviewer", "evaluator"):
        assert name in services, f"Thiếu service '{name}' trong docker-compose.yml"
        assert isinstance(services[name], dict)

    for healthy_svc in ("postgres", "interviewer"):
        healthcheck = services[healthy_svc].get("healthcheck")
        assert isinstance(healthcheck, dict), f"Service '{healthy_svc}' thiếu healthcheck"
        assert "test" in healthcheck, f"Healthcheck của '{healthy_svc}' thiếu 'test'"

    api_depends = services["interviewer"].get("depends_on")
    assert isinstance(api_depends, dict), "interviewer.depends_on phải là mapping có condition"
    if "postgres" in api_depends:
        assert isinstance(api_depends["postgres"], dict)
        assert api_depends["postgres"].get("condition") == "service_healthy"

    worker_depends = services["evaluator"].get("depends_on")
    if worker_depends is not None:
        assert isinstance(worker_depends, dict)
        if "postgres" in worker_depends:
            assert isinstance(worker_depends["postgres"], dict)
            assert worker_depends["postgres"].get("condition") == "service_healthy"

    for ro_svc in ("interviewer", "evaluator"):
        assert services[ro_svc].get("read_only") is True, f"'{ro_svc}' phải đặt read_only: true"
        tmpfs_list = _normalize_tmpfs(services[ro_svc].get("tmpfs"))
        assert any(item == "/tmp" or item.startswith("/tmp:") for item in tmpfs_list), (
            f"'{ro_svc}' phải có tmpfs cho /tmp"
        )


def test_compose_api_isolated_from_sealed_db_worker_credentials_and_data_volumes() -> None:
    """interviewer không nhận SEALED_DATABASE_URL, env_file, khóa evaluator hay mount data."""
    compose = _load_compose()
    api_svc = compose["services"]["interviewer"]
    api_env = _normalize_env(api_svc.get("environment"))

    assert "SEALED_DATABASE_URL" not in api_env
    assert all("SEALED" not in key.upper() for key in api_env)

    for key, val in api_env.items():
        if val is None:
            continue
        assert "DB_EVALUATOR_PASSWORD" not in val, (
            f"interviewer.environment[{key}] chứa DB_EVALUATOR_PASSWORD"
        )
        assert "evaluator_app" not in val, f"interviewer.environment[{key}] chứa role evaluator_app"
        assert "/sealed" not in val, f"interviewer.environment[{key}] trỏ tới database /sealed"

    assert not api_svc.get("env_file"), (
        "interviewer không được dùng env_file để tránh lọt biến nhạy cảm"
    )

    for source, target, _ in _normalize_volumes(api_svc.get("volumes")):
        combined = f"{source} {target}".lower()
        assert "vector_db" not in combined
        assert "data" not in combined


def test_compose_worker_has_sealed_db_readonly_vector_db_and_no_ports() -> None:
    """Service evaluator có SEALED_DATABASE_URL, volume vector_db chỉ đọc (:ro) và không mở cổng."""
    compose = _load_compose()
    worker_svc = compose["services"]["evaluator"]
    worker_env = _normalize_env(worker_svc.get("environment"))

    sealed_url = worker_env.get("SEALED_DATABASE_URL")
    assert sealed_url, "evaluator phải được cấp SEALED_DATABASE_URL"

    volumes = _normalize_volumes(worker_svc.get("volumes"))
    vector_volumes = [
        (src, tgt, ro) for src, tgt, ro in volumes if "vector_db" in src or "vector_db" in tgt
    ]
    assert vector_volumes, "evaluator phải mount volume vector_db"
    for src, tgt, ro in vector_volumes:
        assert ro is True, f"Volume vector_db ({src}:{tgt}) của evaluator phải là :ro"

    assert not worker_svc.get("ports"), "evaluator không được mở ports"


def _load_dev_compose() -> dict[str, Any]:
    """Đọc docker-compose.dev.yml (override khi phát triển giao diện)."""
    yaml = pytest.importorskip("yaml")
    assert DEV_COMPOSE_PATH.is_file(), f"Thiếu file {DEV_COMPOSE_PATH}"
    data = yaml.safe_load(DEV_COMPOSE_PATH.read_text(encoding="utf-8"))
    assert isinstance(data, dict)
    return data


def test_compose_ports_bind_localhost_only_and_api_not_exposed() -> None:
    """Ports chỉ bind 127.0.0.1; `interviewer` đi qua nginx, chỉ file dev mở 127.0.0.1:8000."""
    compose = _load_compose()
    services = compose["services"]

    for svc_name, svc_cfg in services.items():
        ports = svc_cfg.get("ports") or []
        assert isinstance(ports, list)
        for port_entry in ports:
            assert _is_localhost_port(port_entry), (
                f"Service '{svc_name}' mở cổng ngoài localhost: {port_entry}"
            )

    assert not services["interviewer"].get("ports"), (
        "interviewer không được mở cổng ra máy (đi qua frontend)"
    )
    frontend_ports = services["frontend"].get("ports") or []
    assert frontend_ports, "frontend phải mở cổng giao diện trên 127.0.0.1"

    dev_services = _load_dev_compose()["services"]
    dev_api_ports = dev_services["interviewer"].get("ports") or []
    assert any(_is_api_localhost_8000_port(p) for p in dev_api_ports), (
        f"docker-compose.dev.yml phải mở interviewer ở 127.0.0.1:8000, hiện có: {dev_api_ports}"
    )


def test_compose_database_roles_and_postgres_password_isolated() -> None:
    """Mỗi dịch vụ dùng đúng role của mình; ngoài postgres không ai có PG pw."""
    compose = _load_compose()
    services = compose["services"]

    api_env = _normalize_env(services["interviewer"].get("environment"))
    api_url = api_env.get("SESSION_DATABASE_URL") or ""
    api_match = URL_CREDENTIAL_RE.search(api_url)
    assert api_match is not None, "interviewer phải cấu hình SESSION_DATABASE_URL có thông tin role"
    assert api_match.group(1) == "interviewer_app"

    worker_env = _normalize_env(services["evaluator"].get("environment"))
    for url_key in ("SESSION_DATABASE_URL", "SEALED_DATABASE_URL"):
        url_val = worker_env.get(url_key) or ""
        match = URL_CREDENTIAL_RE.search(url_val)
        assert match is not None, f"evaluator.{url_key} thiếu thông tin role"
        assert match.group(1) == "evaluator_app"
    assert worker_env["SEALED_DATABASE_URL"].rstrip("/").endswith("/sealed")  # type: ignore[union-attr]

    for svc_name, svc_cfg in services.items():
        if svc_name in {"postgres", "migrate"}:
            continue
        env_map = _normalize_env(svc_cfg.get("environment"))
        assert "DB_ADMIN_PASSWORD" not in env_map
        for key, val in env_map.items():
            if val is not None:
                assert "DB_ADMIN_PASSWORD" not in val, (
                    f"{svc_name}.environment[{key}] không được tham chiếu DB_ADMIN_PASSWORD"
                )

    if "migrate" in services:
        migrate_env = _normalize_env(services["migrate"].get("environment"))
        for key, val in migrate_env.items():
            if val is None:
                continue
            assert "interviewer_app" not in val, (
                f"migrate.environment[{key}] không được dùng interviewer_app"
            )
            assert "evaluator_app" not in val, (
                f"migrate.environment[{key}] không được dùng evaluator_app"
            )

    assert "DB_INTERVIEWER_PASSWORD" not in worker_env
    for val in worker_env.values():
        if val is not None:
            assert "DB_INTERVIEWER_PASSWORD" not in val


def test_compose_has_no_hardcoded_secrets_or_passwords() -> None:
    """Không có mật khẩu hay khóa API viết cứng trong docker-compose.yml (chỉ dùng ${VAR})."""
    compose = _load_compose()
    for svc_name, svc_cfg in compose["services"].items():
        env_map = _normalize_env(svc_cfg.get("environment"))
        for key, val in env_map.items():
            if val is None:
                continue
            if _is_secret_env_key(key):
                assert PURE_VAR_REF_RE.match(val), (
                    f"{svc_name}.environment[{key}] phải dùng tham chiếu ${{VAR}}, nhận: {val!r}"
                )
            if "://" in val and "@" in val:
                cred_match = URL_CREDENTIAL_RE.search(val)
                assert cred_match is not None, (
                    f"{svc_name}.environment[{key}] có URL chứa '@' không đúng mẫu"
                )
                password_part = cred_match.group(2)
                assert PURE_VAR_REF_RE.match(password_part), (
                    f"Mật khẩu trong {svc_name}.environment[{key}] phải là ${{VAR}}"
                )


def test_compose_variables_all_documented_in_env_example() -> None:
    """Mọi biến môi trường tham chiếu trong docker-compose.yml đều có mặt trong .env.example."""
    compose = _load_compose()
    assert ENV_EXAMPLE_PATH.is_file(), f"Thiếu file {ENV_EXAMPLE_PATH}"

    compose_vars = _extract_compose_var_refs(compose)
    _, env_example_vars = _parse_env_example(ENV_EXAMPLE_PATH)

    missing = sorted(compose_vars - env_example_vars)
    assert missing == [], f"Biến có trong compose nhưng thiếu trong .env.example: {missing}"


def test_dockerfile_runs_non_root_and_excludes_unsafe_copy_env_and_data() -> None:
    """Dockerfile chạy user khác root/0 ở stage cuối, không COPY . ., .env hay data/."""
    assert DOCKERFILE_PATH.is_file(), f"Thiếu file {DOCKERFILE_PATH}"
    content = DOCKERFILE_PATH.read_text(encoding="utf-8")
    instructions = _parse_dockerfile_instructions(content)

    from_indices = [idx for idx, (instr, _) in enumerate(instructions) if instr == "FROM"]
    assert from_indices, "Dockerfile phải có ít nhất một lệnh FROM"
    final_stage = instructions[from_indices[-1] + 1 :]

    user_instrs = [args for instr, args in final_stage if instr == "USER"]
    assert user_instrs, "Stage runtime cuối cùng của Dockerfile phải có lệnh USER"
    final_user = user_instrs[-1].split(":", 1)[0].strip()
    assert final_user not in {"", "root", "0"}, (
        f"Dockerfile không được chạy dưới user root/0 (hiện tại: {final_user!r})"
    )

    for instr, args in instructions:
        assert ".env" not in args, f"Dockerfile không được tham chiếu .env ở {instr}: {args}"
        if instr not in {"COPY", "ADD"}:
            continue
        for src in _extract_copy_sources(args):
            norm_src = src.strip()
            assert norm_src not in {".", "./", "/"}, f"Không được {instr} toàn bộ repo: {args}"
            assert ".env" not in norm_src, f"Không được {instr} file .env: {args}"
            assert norm_src != "data" and not norm_src.startswith("data/"), (
                f"Không được {instr} thư mục data/: {args}"
            )


def test_dockerignore_excludes_sensitive_and_unnecessary_paths() -> None:
    """.dockerignore loại trừ .env, .venv, data/reference_books, PDF ghi chú và .git."""
    assert DOCKERIGNORE_PATH.is_file(), f"Thiếu file {DOCKERIGNORE_PATH}"
    lines = DOCKERIGNORE_PATH.read_text(encoding="utf-8").splitlines()

    must_ignore = (
        ".env",
        ".env.local",
        ".venv/bin/python",
        "data/reference_books/book.pdf",
        "data/reference_books/notes.txt",
        "data/interview_bank/notes.pdf",
        "notes.pdf",
        ".git/config",
    )
    for rel_path in must_ignore:
        assert _is_dockerignored(lines, rel_path), f".dockerignore phải loại '{rel_path}'"

    must_keep = ("src/api/main.py", "pyproject.toml", "uv.lock")
    for rel_path in must_keep:
        assert not _is_dockerignored(lines, rel_path), f".dockerignore không được loại '{rel_path}'"


def test_env_example_secrets_empty_and_settings_fields_covered() -> None:
    """Biến bí mật trong .env.example để rỗng; đủ các field của Settings (gồm P1/P2)."""
    assert ENV_EXAMPLE_PATH.is_file(), f"Thiếu file {ENV_EXAMPLE_PATH}"
    active_vars, all_declared_vars = _parse_env_example(ENV_EXAMPLE_PATH)

    core_secrets = (
        "DB_ADMIN_PASSWORD",
        "DB_INTERVIEWER_PASSWORD",
        "DB_EVALUATOR_PASSWORD",
        "LLM_API_KEY",
        "STT_API_KEY",
        "EMBEDDING_API_KEY",
        "RATE_LIMIT_IP_SALT",
    )
    for key in core_secrets:
        assert key in active_vars, f".env.example thiếu khai báo biến '{key}'"
        assert active_vars[key] == "", f"Biến bí mật '{key}' trong .env.example phải để rỗng"

    for key, val in active_vars.items():
        if _is_secret_env_key(key):
            assert val == "", f"Biến bí mật '{key}' trong .env.example không được có giá trị sẵn"

    settings_fields = set(Settings.model_fields.keys())
    missing_from_settings = sorted(P1_P2_SETTINGS_FIELDS - settings_fields)
    assert missing_from_settings == [], (
        f"Settings thiếu field P1/P2 theo plan: {missing_from_settings}"
    )

    missing_p1_p2_env = sorted(
        field.upper() for field in P1_P2_SETTINGS_FIELDS if field.upper() not in all_declared_vars
    )
    assert missing_p1_p2_env == [], f".env.example thiếu biến cấu hình P1/P2: {missing_p1_p2_env}"

    missing_all_env = sorted(
        field.upper()
        for field in settings_fields
        if not field.startswith(INTERNAL_SETTINGS_PREFIXES)
        and field.upper() not in all_declared_vars
    )
    assert missing_all_env == [], (
        f".env.example thiếu các biến ứng với Settings.model_fields: {missing_all_env}"
    )


def test_shell_scripts_use_lf_and_gitattributes_enforces_sh_lf() -> None:
    """Mọi file .sh dùng line ending LF và .gitattributes ép *.sh text eol=lf."""
    sh_files = _iter_repo_shell_scripts(PROJECT_ROOT)
    assert sh_files, "Không tìm thấy file .sh nào trong repo"

    rel_paths = {p.relative_to(PROJECT_ROOT).as_posix() for p in sh_files}
    assert "docker/postgres/init/01_roles_and_databases.sh" in rel_paths

    crlf_files: list[str] = []
    for sh_path in sh_files:
        raw_bytes = sh_path.read_bytes()
        if b"\r" in raw_bytes:
            crlf_files.append(sh_path.relative_to(PROJECT_ROOT).as_posix())
    assert crlf_files == [], f"Các file .sh chứa CR/CRLF: {crlf_files}"

    assert GITATTRIBUTES_PATH.is_file(), f"Thiếu file {GITATTRIBUTES_PATH}"
    has_sh_lf_rule = False
    for raw_line in GITATTRIBUTES_PATH.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        tokens = line.split()
        if tokens[0] == "*.sh" and "text" in tokens[1:] and "eol=lf" in tokens[1:]:
            has_sh_lf_rule = True
            break
    assert has_sh_lf_rule, ".gitattributes phải có dòng '*.sh text eol=lf'"


def _is_root_owner(owner_spec: str) -> bool:
    """Kiểm tra chuỗi owner[:group] có phải hoàn toàn thuộc root/0 hay không."""
    parts = [part.strip() for part in owner_spec.split(":")]
    if not parts or not parts[0]:
        return False
    return all(part in {"0", "root"} for part in parts if part)


def _targets_venv_or_src(paths: list[str]) -> bool:
    """Kiểm tra danh sách đường dẫn có trỏ tới .venv, src hoặc thư mục gốc chứa chúng."""
    for raw_path in paths:
        norm = raw_path.strip().strip("'\"").rstrip("/")
        if norm in {".", "/app"}:
            return True
        segments = [seg for seg in norm.split("/") if seg and seg != "."]
        if any(seg in {".venv", "src"} for seg in segments):
            return True
    return False


def _extract_copy_chown_and_paths(args: str) -> tuple[str | None, list[str]]:
    """Trích giá trị --chown (nếu có) và toàn bộ đường dẫn nguồn/đích của COPY/ADD."""
    text = args.strip()
    chown_owner: str | None = None
    while text.startswith("--"):
        parts = text.split(None, 1)
        flag = parts[0]
        if flag.startswith("--chown="):
            chown_owner = flag.split("=", 1)[1]
        if len(parts) < 2:
            return chown_owner, []
        text = parts[1].strip()

    if text.startswith("["):
        tokens = json.loads(text)
        assert isinstance(tokens, list)
        return chown_owner, [str(tok) for tok in tokens]

    return chown_owner, shlex.split(text)


def test_compose_and_env_example_configure_trusted_proxy_hops() -> None:
    """Compose mặc định 1 hop (nginx của frontend); file dev đặt 0; .env.example khai báo 1."""
    compose = _load_compose()
    api_env = _normalize_env(compose["services"]["interviewer"].get("environment"))

    assert "TRUSTED_PROXY_HOPS" in api_env, "interviewer.environment thiếu biến TRUSTED_PROXY_HOPS"
    compose_val = (api_env["TRUSTED_PROXY_HOPS"] or "").strip()
    assert compose_val in {"1", "${TRUSTED_PROXY_HOPS:-1}"}, (
        f"TRUSTED_PROXY_HOPS trong compose phải mặc định 1, hiện tại: {compose_val!r}"
    )

    dev_env = _normalize_env(_load_dev_compose()["services"]["interviewer"].get("environment"))
    assert (dev_env.get("TRUSTED_PROXY_HOPS") or "").strip() == "0", (
        "docker-compose.dev.yml mở thẳng interviewer nên phải đặt TRUSTED_PROXY_HOPS=0"
    )

    assert ENV_EXAMPLE_PATH.is_file(), f"Thiếu file {ENV_EXAMPLE_PATH}"
    declared_hops: list[str] = []
    for raw_line in ENV_EXAMPLE_PATH.read_text(encoding="utf-8").splitlines():
        match = ENV_LINE_RE.match(raw_line.strip())
        if match and match.group(1) == "TRUSTED_PROXY_HOPS":
            declared_hops.append(_strip_inline_comment(match.group(2)))

    assert declared_hops, ".env.example thiếu khai báo biến TRUSTED_PROXY_HOPS"
    assert declared_hops[-1] == "1", (
        f"TRUSTED_PROXY_HOPS trong .env.example phải mặc định 1, hiện tại: {declared_hops[-1]!r}"
    )


def test_dockerfile_does_not_chown_venv_or_src_to_runtime_user() -> None:
    """Dockerfile stage cuối không chown .venv hay src sang user chạy (chỉ root sở hữu)."""
    assert DOCKERFILE_PATH.is_file(), f"Thiếu file {DOCKERFILE_PATH}"
    instructions = _parse_dockerfile_instructions(DOCKERFILE_PATH.read_text(encoding="utf-8"))
    from_indices = [idx for idx, (instr, _) in enumerate(instructions) if instr == "FROM"]
    assert from_indices, "Dockerfile phải có ít nhất một lệnh FROM"
    final_stage = instructions[from_indices[-1] + 1 :]

    copy_paths: list[str] = []
    for instr, args in final_stage:
        if instr in {"COPY", "ADD"}:
            chown_owner, paths = _extract_copy_chown_and_paths(args)
            copy_paths.extend(paths)
            if (
                chown_owner is not None
                and not _is_root_owner(chown_owner)
                and _targets_venv_or_src(paths)
            ):
                pytest.fail(f"Dockerfile không được {instr} --chown={chown_owner} cho .venv/src")
        elif instr == "RUN":
            for cmd in re.split(r"&&|\|\||;|\n", args):
                try:
                    tokens = shlex.split(cmd)
                except ValueError:
                    tokens = cmd.split()
                if "chown" not in tokens:
                    continue
                after_chown = tokens[tokens.index("chown") + 1 :]
                positional = [tok for tok in after_chown if not tok.startswith("-")]
                if len(positional) >= 2:
                    owner, targets = positional[0], positional[1:]
                    if not _is_root_owner(owner) and _targets_venv_or_src(targets):
                        pytest.fail(f"Dockerfile không được chown {owner} cho .venv/src: {cmd}")

    assert any(".venv" in p for p in copy_paths), "Stage cuối phải COPY .venv từ stage build"
    assert any("src" in p for p in copy_paths), "Stage cuối phải COPY src từ stage build"


def _targets_scripts_or_migrations(paths: list[str]) -> bool:
    """Kiểm tra danh sách đường dẫn có trỏ tới scripts hoặc migrations hay không."""
    for raw_path in paths:
        norm = raw_path.strip().strip("'\"").rstrip("/")
        segments = [seg for seg in norm.split("/") if seg and seg != "."]
        if any(seg in {"scripts", "migrations"} for seg in segments):
            return True
    return False


def test_dockerfile_copies_common_and_migrations_and_uses_uv_bytecode_cache() -> None:
    """Dockerfile copy scripts/_common.py, migrations/, bật UV_COMPILE_BYTECODE=1 và cache uv."""
    assert DOCKERFILE_PATH.is_file(), f"Thiếu file {DOCKERFILE_PATH}"
    content = DOCKERFILE_PATH.read_text(encoding="utf-8")
    instructions = _parse_dockerfile_instructions(content)
    from_indices = [idx for idx, (instr, _) in enumerate(instructions) if instr == "FROM"]
    assert from_indices
    final_stage = instructions[from_indices[-1] + 1 :]

    all_copy_sources: list[str] = []
    for instr, args in instructions:
        if instr in {"COPY", "ADD"}:
            all_copy_sources.extend(_extract_copy_sources(args))

    assert any(
        src.rstrip("/") in {"scripts", "scripts/_common.py", "./scripts"}
        for src in all_copy_sources
    ), "Dockerfile phải COPY scripts/_common.py (hoặc thư mục scripts/)"
    assert any(
        src.rstrip("/") in {"migrations", "./migrations"} or src.startswith("migrations/")
        for src in all_copy_sources
    ), "Dockerfile phải COPY thư mục migrations/"

    final_copy_paths: list[str] = []
    for instr, args in final_stage:
        if instr in {"COPY", "ADD"}:
            chown_owner, paths = _extract_copy_chown_and_paths(args)
            final_copy_paths.extend(paths)
            if (
                chown_owner is not None
                and not _is_root_owner(chown_owner)
                and _targets_scripts_or_migrations(paths)
            ):
                pytest.fail(
                    f"Dockerfile không được {instr} --chown={chown_owner} cho scripts/migrations"
                )
    assert any("scripts" in p for p in final_copy_paths)
    assert any("migrations" in p for p in final_copy_paths)

    env_text = "\n".join(args for instr, args in instructions if instr == "ENV")
    assert "UV_COMPILE_BYTECODE=1" in env_text
    assert "UV_COMPILE_BYTECODE=0" not in env_text

    run_cmds = [args for instr, args in instructions if instr == "RUN"]
    assert any(
        "--mount=type=cache" in cmd and "/root/.cache/uv" in cmd and "uv sync" in cmd
        for cmd in run_cmds
    ), "Dockerfile phải dùng BuildKit cache mount /root/.cache/uv cho uv sync"


def test_dockerignore_keeps_migrations_directory() -> None:
    """.dockerignore không được loại trừ thư mục migrations/ để image chạy được migrate."""
    assert DOCKERIGNORE_PATH.is_file(), f"Thiếu file {DOCKERIGNORE_PATH}"
    lines = DOCKERIGNORE_PATH.read_text(encoding="utf-8").splitlines()
    assert not _is_dockerignored(lines, "migrations/interview/001_init.sql")
    assert not _is_dockerignored(lines, "migrations/sealed/001_init.sql")


def test_compose_migrate_service_and_service_completed_dependencies() -> None:
    """Có service migrate chạy một lần; interviewer và evaluator đợi migrate xong."""
    compose = _load_compose()
    services = compose["services"]
    assert "migrate" in services, "docker-compose.yml thiếu service migrate"
    migrate = services["migrate"]
    assert isinstance(migrate, dict)

    assert migrate.get("restart") in ("no", False)
    cmd = migrate.get("command") or migrate.get("entrypoint") or ""
    cmd_text = " ".join(str(part) for part in cmd) if isinstance(cmd, list) else str(cmd)
    assert "scripts.migrate" in cmd_text
    assert "interview" in cmd_text
    assert "sealed" in cmd_text

    mig_depends = migrate.get("depends_on")
    assert isinstance(mig_depends, dict)
    assert isinstance(mig_depends.get("postgres"), dict)
    assert mig_depends["postgres"].get("condition") == "service_healthy"

    for svc_name in ("interviewer", "evaluator"):
        depends = services[svc_name].get("depends_on")
        assert isinstance(depends, dict), f"{svc_name}.depends_on phải là mapping"
        assert isinstance(depends.get("migrate"), dict), f"{svc_name} phải phụ thuộc migrate"
        assert depends["migrate"].get("condition") == "service_completed_successfully"


def test_compose_requires_rate_limit_ip_salt() -> None:
    """Service interviewer trong compose bắt buộc phải có RATE_LIMIT_IP_SALT qua toán tử :?."""
    compose = _load_compose()
    api_env = _normalize_env(compose["services"]["interviewer"].get("environment"))
    val = (api_env.get("RATE_LIMIT_IP_SALT") or "").strip()
    assert re.fullmatch(r"\$\{RATE_LIMIT_IP_SALT:\?[^}]*\}", val), (
        f"RATE_LIMIT_IP_SALT trong compose phải bắt buộc với :?, hiện tại: {val!r}"
    )


def test_compose_shared_interview_rules_anchor_named_fastembed_volume_and_worker_hardening() -> (
    None
):
    """Anchor chung cho luật phỏng vấn, named volume fastembed và evaluator hardened."""
    raw_text = COMPOSE_PATH.read_text(encoding="utf-8")
    anchors = {
        name for name in re.findall(r"&([A-Za-z0-9_-]+)", raw_text) if name != "default-logging"
    }
    assert any(len(re.findall(rf"\*{re.escape(name)}\b", raw_text)) >= 2 for name in anchors), (
        "docker-compose.yml phải có anchor YAML chung cho biến dùng ở interviewer và evaluator"
    )

    compose = _load_compose()
    services = compose["services"]
    api_env = _normalize_env(services["interviewer"].get("environment"))
    worker_env = _normalize_env(services["evaluator"].get("environment"))

    for key in INTERVIEW_RULE_ENV_KEYS:
        assert key in api_env, f"interviewer.environment thiếu biến luật phỏng vấn {key}"
        assert key in worker_env, f"evaluator.environment thiếu biến luật phỏng vấn {key}"
        assert api_env[key] == worker_env[key], f"Biến {key} lệch giữa interviewer và evaluator"

    top_volumes = compose.get("volumes")
    assert isinstance(top_volumes, dict) and "fastembed_cache" in top_volumes

    worker_svc = services["evaluator"]
    worker_vols = _normalize_volumes(worker_svc.get("volumes"))
    fastembed_vols = [
        (src, tgt, ro) for src, tgt, ro in worker_vols if "fastembed" in src or "fastembed" in tgt
    ]
    assert fastembed_vols, "evaluator phải gắn volume cache fastembed"
    for src, _tgt, ro in fastembed_vols:
        assert src == "fastembed_cache"
        assert not src.startswith(".") and not src.startswith("/")
        assert ro is False

    probing_vols = [
        (src, tgt, ro)
        for src, tgt, ro in worker_vols
        if "project_probing_patterns" in src or "project_probing_patterns" in tgt
    ]
    assert probing_vols, "evaluator phải mount chỉ đọc project_probing_patterns.json"
    assert all(ro is True for _, _, ro in probing_vols)

    worker_hc = worker_svc.get("healthcheck")
    assert isinstance(worker_hc, dict) and "test" in worker_hc

    deploy_limits = (
        worker_svc.get("deploy", {}).get("resources", {}).get("limits", {})
        if isinstance(worker_svc.get("deploy"), dict)
        else {}
    )
    has_mem_limit = bool(worker_svc.get("mem_limit") or deploy_limits.get("memory"))
    assert has_mem_limit, "evaluator phải có giới hạn bộ nhớ (mem_limit hoặc deploy.limits.memory)"


def test_ci_workflow_has_postgres_db_tests_and_docker_build() -> None:
    """ci.yml có service postgres:17, chạy init + migrate + pytest -m db và bước docker build."""
    yaml = pytest.importorskip("yaml")
    assert CI_WORKFLOW_PATH.is_file(), f"Thiếu file {CI_WORKFLOW_PATH}"
    raw = CI_WORKFLOW_PATH.read_text(encoding="utf-8")
    for secret_prefix in ("AIza", "gsk_", "sk-"):
        assert secret_prefix not in raw

    workflow = yaml.safe_load(raw)
    assert isinstance(workflow, dict)
    jobs = workflow.get("jobs", {})
    assert isinstance(jobs, dict)

    pg_jobs = [
        job
        for job in jobs.values()
        if isinstance(job, dict)
        and isinstance(job.get("services"), dict)
        and "postgres" in job["services"]
    ]
    assert pg_jobs, "ci.yml phải có job gắn service postgres để chạy test -m db"
    pg_service = pg_jobs[0]["services"]["postgres"]
    assert str(pg_service.get("image", "")).startswith("postgres:17")

    all_runs: list[str] = []
    for job in jobs.values():
        if not isinstance(job, dict):
            continue
        for step in job.get("steps") or []:
            if isinstance(step, dict) and isinstance(step.get("run"), str):
                all_runs.append(step["run"])
    combined_runs = "\n".join(all_runs)

    assert "docker/postgres/init" in combined_runs
    assert "scripts.migrate" in combined_runs
    assert re.search(r"pytest[^\n]*-m\s+['\"]?db\b", combined_runs), (
        "ci.yml phải có bước chạy pytest -m db"
    )
    assert "docker build" in combined_runs
    assert "docker push" not in combined_runs


def test_byok_env_example_and_compose_encryption_key_interpolation() -> None:
    """.env.example để BYOK_ENCRYPTION_KEY rỗng/BYOK_ENABLED=false; compose chỉ nội suy biến."""
    assert _is_secret_env_key("BYOK_ENCRYPTION_KEY") is True

    assert ENV_EXAMPLE_PATH.is_file(), f"Thiếu file {ENV_EXAMPLE_PATH}"
    active_vars, _ = _parse_env_example(ENV_EXAMPLE_PATH)
    assert "BYOK_ENCRYPTION_KEY" in active_vars, ".env.example thiếu BYOK_ENCRYPTION_KEY"
    assert active_vars["BYOK_ENCRYPTION_KEY"] == "", (
        "BYOK_ENCRYPTION_KEY trong .env.example phải có giá trị rỗng"
    )
    assert active_vars.get("BYOK_ENABLED") == "false", (
        "BYOK_ENABLED trong .env.example phải mặc định false"
    )

    compose = _load_compose()
    key_ref_re = re.compile(r"^\$\{BYOK_ENCRYPTION_KEY(?:(?::\?|\?)[^}]*|(?::-|-))?\}$")
    services_with_key: list[str] = []
    for svc_name, svc_cfg in compose["services"].items():
        if not isinstance(svc_cfg, dict):
            continue
        env_map = _normalize_env(svc_cfg.get("environment"))
        if "BYOK_ENCRYPTION_KEY" not in env_map:
            continue
        services_with_key.append(svc_name)
        val = env_map["BYOK_ENCRYPTION_KEY"]
        assert val is not None and key_ref_re.fullmatch(val.strip()), (
            f"{svc_name}.environment[BYOK_ENCRYPTION_KEY] phải là nội suy "
            f"${{BYOK_ENCRYPTION_KEY...}}, nhận: {val!r}"
        )

    assert services_with_key, (
        "docker-compose.yml phải truyền BYOK_ENCRYPTION_KEY vào ít nhất một service"
    )


def test_ci_workflow_has_frontend_job_and_docker_build() -> None:
    """ci.yml có job frontend pin SHA 40 hex, chạy đủ lệnh npm và có docker build frontend."""
    yaml = pytest.importorskip("yaml")
    assert CI_WORKFLOW_PATH.is_file(), f"Thiếu file {CI_WORKFLOW_PATH}"
    workflow = yaml.safe_load(CI_WORKFLOW_PATH.read_text(encoding="utf-8"))
    assert isinstance(workflow, dict)
    jobs = workflow.get("jobs", {})
    assert isinstance(jobs, dict)

    assert "frontend" in jobs, "ci.yml thiếu job khóa 'frontend'"
    frontend_job = jobs["frontend"]
    assert isinstance(frontend_job, dict)

    defaults = frontend_job.get("defaults")
    default_run = defaults.get("run") if isinstance(defaults, dict) else None
    default_wd = default_run.get("working-directory") if isinstance(default_run, dict) else None

    sha_pin_re = re.compile(r"^[^@\s]+@[0-9a-fA-F]{40}$")
    uses_refs: list[str] = []
    frontend_runs: list[str] = []
    for step in frontend_job.get("steps") or []:
        if not isinstance(step, dict):
            continue
        uses_val = step.get("uses")
        if isinstance(uses_val, str):
            uses_refs.append(uses_val.strip())
        run_val = step.get("run")
        if isinstance(run_val, str):
            step_wd = step.get("working-directory") or default_wd
            norm_wd = (
                step_wd.strip().removeprefix("./").rstrip("/") if isinstance(step_wd, str) else ""
            )
            if norm_wd == "frontend":
                frontend_runs.append(run_val)

    assert uses_refs, "Job frontend phải có ít nhất một bước uses"
    for uses_ref in uses_refs:
        assert sha_pin_re.fullmatch(uses_ref), (
            f"uses trong job frontend phải pin theo SHA 40 hex: {uses_ref!r}"
        )

    combined_frontend_runs = "\n".join(frontend_runs)
    required_cmds = (
        "npm ci",
        "npm run lint",
        "npm run typecheck",
        "npm test",
        "npm run build",
    )
    for required_cmd in required_cmds:
        assert re.search(rf"\b{re.escape(required_cmd)}\b", combined_frontend_runs), (
            f"Job frontend thiếu bước chạy '{required_cmd}' với working-directory 'frontend'"
        )

    all_runs: list[str] = []
    for job in jobs.values():
        if not isinstance(job, dict):
            continue
        for step in job.get("steps") or []:
            if isinstance(step, dict) and isinstance(step.get("run"), str):
                all_runs.append(step["run"])
    combined_all_runs = "\n".join(all_runs)
    docker_frontend_re = re.compile(
        r"docker\s+build\b[^\n]*(?:\s(?:\./)?frontend(?:/|\b)|-f\s+(?:\./)?frontend/Dockerfile\b)"
    )
    assert docker_frontend_re.search(combined_all_runs), (
        "ci.yml phải có lệnh docker build trỏ tới frontend"
    )


def _dockerfile_stages() -> dict[str, list[tuple[str, str]]]:
    """Tách Dockerfile thành các stage đặt tên (`FROM ... AS tên`): tên -> danh sách chỉ thị."""
    stages: dict[str, list[tuple[str, str]]] = {}
    current: list[tuple[str, str]] | None = None
    instructions = _parse_dockerfile_instructions(DOCKERFILE_PATH.read_text(encoding="utf-8"))
    for instr, args in instructions:
        if instr == "FROM":
            match = re.search(r"\bAS\s+(\S+)\s*$", args, flags=re.IGNORECASE)
            assert match, f"Mọi lệnh FROM phải đặt tên stage bằng AS: {args!r}"
            current = []
            stages[match.group(1)] = current
        elif current is not None:
            current.append((instr, args))
    return stages


def test_dockerfile_has_interviewer_and_evaluator_targets_with_separate_dependencies() -> None:
    """Hai target runtime; chỉ nhánh build evaluator cài extra `evaluator`, cả hai bỏ nhóm dev."""
    stages = _dockerfile_stages()
    assert {"interviewer", "evaluator"} <= set(stages)

    def sync_commands(stage: str) -> list[str]:
        return [args for instr, args in stages[stage] if instr == "RUN" and "uv sync" in args]

    interviewer_sync = sync_commands("build-interviewer")
    evaluator_sync = sync_commands("build-evaluator")
    assert interviewer_sync and evaluator_sync
    for cmd in interviewer_sync + evaluator_sync:
        assert "--frozen" in cmd and "--no-dev" in cmd
    assert all("--extra evaluator" not in cmd for cmd in interviewer_sync), (
        "Image interviewer không được cài extra evaluator (fastembed)"
    )
    assert any("--extra evaluator" in cmd for cmd in evaluator_sync)

    for target, build_stage in (
        ("interviewer", "build-interviewer"),
        ("evaluator", "build-evaluator"),
    ):
        copies = [args for instr, args in stages[target] if instr == "COPY"]
        assert copies and all(f"--from={build_stage}" in args for args in copies), (
            f"Target {target} chỉ được lấy file từ stage {build_stage}"
        )
        users = [args for instr, args in stages[target] if instr == "USER"]
        assert users and users[-1].split(":", 1)[0] == "10001", (
            f"Target {target} phải chạy bằng uid 10001"
        )
        for instr, args in stages[target]:
            if instr == "COPY":
                chown_owner, paths = _extract_copy_chown_and_paths(args)
                assert (
                    chown_owner is None
                    or _is_root_owner(chown_owner)
                    or not (_targets_venv_or_src(paths) or _targets_scripts_or_migrations(paths))
                ), f"Target {target} không được chown mã nguồn sang user chạy: {args}"


def test_dockerfile_default_target_is_evaluator_last_stage() -> None:
    """Stage cuối là `evaluator` (các test Dockerfile khác coi stage cuối là image chạy chính)."""
    assert list(_dockerfile_stages())[-1] == "evaluator"


def test_compose_builds_each_service_from_the_matching_dockerfile_target() -> None:
    """`interviewer` và `migrate` dùng target interviewer, `evaluator` dùng target evaluator."""
    services = _load_compose()["services"]
    expected = {"interviewer": "interviewer", "migrate": "interviewer", "evaluator": "evaluator"}
    for service, target in expected.items():
        build = services[service].get("build")
        assert isinstance(build, dict), f"{service}.build phải là mapping có target"
        assert build.get("target") == target, f"{service} phải build target {target}"
    assert services["interviewer"]["image"] == services["migrate"]["image"]
    assert services["interviewer"]["image"] != services["evaluator"]["image"]


def test_ci_docker_build_job_builds_three_images_and_checks_fastembed_absence() -> None:
    """Job docker-build dựng 3 image và kiểm image interviewer không có fastembed."""
    yaml = pytest.importorskip("yaml")
    workflow = yaml.safe_load(CI_WORKFLOW_PATH.read_text(encoding="utf-8"))
    steps = workflow["jobs"]["docker-build"]["steps"]
    runs = "\n".join(step["run"] for step in steps if isinstance(step.get("run"), str))

    assert re.search(r"docker\s+build\b[^\n]*--target\s+interviewer\b", runs)
    assert re.search(r"docker\s+build\b[^\n]*--target\s+evaluator\b", runs)
    assert re.search(r"docker\s+build\b[^\n]*\sfrontend\s*$", runs, flags=re.MULTILINE)
    assert "docker push" not in runs
    assert "find_spec('fastembed')" in runs, "CI phải kiểm image interviewer không có fastembed"


def test_pyproject_keeps_fastembed_out_of_core_dependencies() -> None:
    """fastembed nằm ở extra `evaluator` và nhóm `dev` (để pytest chạy), không ở dependency lõi."""
    import tomllib

    data = tomllib.loads((PROJECT_ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    core = " ".join(data["project"]["dependencies"]).lower()
    extra = " ".join(data["project"]["optional-dependencies"]["evaluator"]).lower()
    dev = " ".join(data["dependency-groups"]["dev"]).lower()
    assert "fastembed" not in core
    assert "fastembed" in extra
    assert "fastembed" in dev, "Nhóm dev phải kéo fastembed để `uv sync` mặc định chạy đủ test"
    assert "httpx" in core, "adapter Cloud Tasks và Gemini dùng httpx nên phải ở dependency lõi"


FIREBASE_JSON_PATH = PROJECT_ROOT / "firebase.json"
NGINX_CONF_PATH = PROJECT_ROOT / "frontend" / "nginx.conf"
GITIGNORE_PATH = PROJECT_ROOT / ".gitignore"
INFRA_DIR = PROJECT_ROOT / "infra"
APP_STACK_DIR = INFRA_DIR / "modules" / "app_stack"


def _strip_hcl_comments(text: str) -> str:
    """Loại bỏ chú thích HCL (#, //, /* */) ngoài chuỗi để kiểm tra tĩnh không dính nhầm comment."""
    out: list[str] = []
    i = 0
    n = len(text)
    in_string = False
    while i < n:
        ch = text[i]
        if in_string:
            out.append(ch)
            if ch == "\\" and i + 1 < n:
                out.append(text[i + 1])
                i += 2
                continue
            if ch == '"':
                in_string = False
            i += 1
            continue
        if ch == '"':
            in_string = True
            out.append(ch)
            i += 1
            continue
        if ch == "#" or (ch == "/" and i + 1 < n and text[i + 1] == "/"):
            while i < n and text[i] != "\n":
                i += 1
            continue
        if ch == "/" and i + 1 < n and text[i + 1] == "*":
            end = text.find("*/", i + 2)
            i = n if end == -1 else end + 2
            continue
        out.append(ch)
        i += 1
    return "".join(out)


def _iter_tf_resources(
    stripped_text: str, resource_type: str | None = None
) -> list[tuple[str, str, str]]:
    """Trích các block `resource "<loại>" "<tên>" { ... }` từ nội dung Terraform đã bỏ comment."""
    results: list[tuple[str, str, str]] = []
    header_re = re.compile(r'\bresource\s+"([^"]+)"\s+"([^"]+)"\s*\{')
    for match in header_re.finditer(stripped_text):
        res_type, res_name = match.group(1), match.group(2)
        if resource_type is not None and res_type != resource_type:
            continue
        depth = 1
        i = match.end()
        n = len(stripped_text)
        in_string = False
        while i < n and depth > 0:
            ch = stripped_text[i]
            if in_string:
                if ch == "\\" and i + 1 < n:
                    i += 2
                    continue
                if ch == '"':
                    in_string = False
            elif ch == '"':
                in_string = True
            elif ch == "{":
                depth += 1
            elif ch == "}":
                depth -= 1
            i += 1
        body = stripped_text[match.end() : i - 1]
        results.append((res_type, res_name, body))
    return results


def _read_tf_files(directory: Path) -> dict[Path, str]:
    """Đọc toàn bộ file `.tf` dưới `directory` (sắp xếp theo đường dẫn)."""
    tf_files = sorted(p for p in directory.rglob("*.tf") if ".terraform" not in p.parts)
    assert tf_files, f"Không tìm thấy file .tf nào trong {directory}"
    return {path: path.read_text(encoding="utf-8") for path in tf_files}


def _find_resource(resources: list[tuple[str, str, str]], res_type: str, res_name: str) -> str:
    """Tìm phần thân một block resource duy nhất theo loại và tên."""
    matches = [
        body for r_type, r_name, body in resources if r_type == res_type and r_name == res_name
    ]
    assert len(matches) == 1, (
        f"Kỳ vọng đúng 1 resource {res_type}.{res_name}, tìm thấy {len(matches)}"
    )
    return matches[0]


def test_firebase_hosting_rewrites_security_headers_and_no_real_project_id() -> None:
    """firebase.json rewrite /api/** -> interviewer trước **, đủ header bảo mật, CSP khớp nginx."""
    assert FIREBASE_JSON_PATH.is_file(), f"Thiếu file {FIREBASE_JSON_PATH}"
    assert NGINX_CONF_PATH.is_file(), f"Thiếu file {NGINX_CONF_PATH}"

    raw_firebase = FIREBASE_JSON_PATH.read_text(encoding="utf-8")
    data = json.loads(raw_firebase)
    hosting = data["hosting"]
    assert hosting["public"] == "frontend/dist"

    rewrites = hosting["rewrites"]
    api_idx = next(
        (i for i, item in enumerate(rewrites) if item.get("source") == "/api/**"),
        None,
    )
    spa_idx = next(
        (
            i
            for i, item in enumerate(rewrites)
            if item.get("source") == "**" and item.get("destination") == "/index.html"
        ),
        None,
    )
    assert api_idx is not None, "firebase.json thiếu rewrite /api/**"
    assert spa_idx is not None, "firebase.json thiếu rewrite ** -> /index.html"
    assert api_idx < spa_idx, "Rewrite /api/** phải đứng trước **"
    assert rewrites[api_idx]["run"] == {
        "serviceId": "interviewer",
        "region": "asia-east1",
    }

    nginx_text = NGINX_CONF_PATH.read_text(encoding="utf-8")
    csp_match = re.search(r'add_header\s+Content-Security-Policy\s+"([^"]+)"', nginx_text)
    assert csp_match is not None, "Không trích được Content-Security-Policy từ frontend/nginx.conf"
    expected_csp = csp_match.group(1)

    headers_rules = hosting["headers"]
    global_rule = next((r for r in headers_rules if r.get("source") == "**"), None)
    assert global_rule is not None, "firebase.json thiếu rule headers cho **"
    global_headers = {h["key"]: h["value"] for h in global_rule["headers"]}

    assert global_headers.get("Content-Security-Policy") == expected_csp
    assert global_headers.get("X-Content-Type-Options") == "nosniff"
    assert global_headers.get("X-Frame-Options") == "DENY"
    assert global_headers.get("Referrer-Policy")
    assert "microphone=(self)" in global_headers.get("Permissions-Policy", "")
    assert "max-age=31536000" in global_headers.get("Strict-Transport-Security", "")

    assets_rule = next((r for r in headers_rules if r.get("source") == "/assets/**"), None)
    assert assets_rule is not None, "firebase.json thiếu rule headers cho /assets/**"
    assets_headers = {h["key"]: h["value"] for h in assets_rule["headers"]}
    assert "immutable" in assets_headers.get("Cache-Control", "")

    assert "projectId" not in raw_firebase
    for prefix in ("AIza", "gsk_", "sk-"):
        assert prefix not in raw_firebase


def test_terraform_app_stack_security_and_rubric_isolation() -> None:
    """Kiểm tra tĩnh Terraform: cô lập rubric, IAM tối thiểu, Cloud SQL kín và scale về 0."""
    app_stack_files = _read_tf_files(APP_STACK_DIR)
    all_infra_files = _read_tf_files(INFRA_DIR)

    app_resources: list[tuple[str, str, str]] = []
    for raw in app_stack_files.values():
        app_resources.extend(_iter_tf_resources(_strip_hcl_comments(raw)))

    infra_resources: list[tuple[str, str, str]] = []
    for raw in all_infra_files.values():
        infra_resources.extend(_iter_tf_resources(_strip_hcl_comments(raw)))

    # (a) interviewer-sa không được đọc secret sealed.
    for res_type, res_name, body in app_resources:
        if res_type != "google_secret_manager_secret_iam_member":
            continue
        member_match = re.search(r"\bmember\s*=\s*(.+)", body)
        secret_match = re.search(r"\bsecret_id\s*=\s*(.+)", body)
        if member_match and "interviewer" in member_match.group(1) and secret_match:
            assert "sealed" not in secret_match.group(1).lower(), (
                f"{res_type}.{res_name} cấp secret chứa 'sealed' cho interviewer"
            )

    secrets_tf = _strip_hcl_comments((APP_STACK_DIR / "secrets.tf").read_text(encoding="utf-8"))
    interviewer_secrets_match = re.search(
        r"\binterviewer_secrets\s*=\s*(.+?)\bevaluator_secrets\b",
        secrets_tf,
        flags=re.DOTALL,
    )
    assert interviewer_secrets_match is not None
    interviewer_secret_ids = re.findall(r'"([^"]+)"', interviewer_secrets_match.group(1))
    assert interviewer_secret_ids, "Phải khai báo danh sách secret cho interviewer"
    for secret_id in interviewer_secret_ids:
        assert "sealed" not in secret_id.lower()
        assert secret_id != "evaluator-session-database-url"

    # (b) Không cấp secretAccessor, owner hay editor ở mức project (và không có owner/editor ở IAM).
    forbidden_project_roles = (
        "roles/secretmanager.secretAccessor",
        "roles/owner",
        "roles/editor",
    )
    for res_type, res_name, body in infra_resources:
        if res_type in {"google_project_iam_member", "google_project_iam_binding"}:
            for role in forbidden_project_roles:
                assert role not in body, f"{res_type}.{res_name} không được cấp {role}"
        if "_iam_" in res_type:
            for role in ("roles/owner", "roles/editor"):
                assert role not in body, f"{res_type}.{res_name} không được cấp {role}"

    # (c) evaluator chỉ nhận ingress nội bộ và không mở cho allUsers/allAuthenticatedUsers.
    evaluator_body = _find_resource(app_resources, "google_cloud_run_v2_service", "evaluator")
    assert re.search(r'\bingress\s*=\s*"INGRESS_TRAFFIC_INTERNAL_ONLY"', evaluator_body)
    run_iam_types = {
        "google_cloud_run_v2_service_iam_member",
        "google_cloud_run_v2_service_iam_binding",
    }
    for res_type, res_name, body in app_resources:
        if res_type in run_iam_types and "evaluator" in body:
            assert "allUsers" not in body, (
                f"{res_type}.{res_name} không được mở evaluator cho allUsers"
            )
            assert "allAuthenticatedUsers" not in body

    # (d) Cloud SQL PostgreSQL 17, không IP public, bắt buộc TLS.
    sql_body = _find_resource(app_resources, "google_sql_database_instance", "main")
    assert re.search(r'\bdatabase_version\s*=\s*"POSTGRES_17"', sql_body)
    assert re.search(r"\bipv4_enabled\s*=\s*false\b", sql_body)
    assert re.search(r'\bssl_mode\s*=\s*"ENCRYPTED_ONLY"', sql_body)

    # (e) Không đặt giá trị secret trong Terraform.
    for res_type, res_name, body in infra_resources:
        if res_type == "google_secret_manager_secret_version":
            assert not re.search(r"\bsecret_data\s*=", body), (
                f"{res_type}.{res_name} không được chứa secret_data"
            )

    # (f) Service interviewer không nhận SEALED_DATABASE_URL.
    run_interviewer_clean = _strip_hcl_comments(
        (APP_STACK_DIR / "run_interviewer.tf").read_text(encoding="utf-8")
    )
    assert "SEALED_DATABASE_URL" not in run_interviewer_clean

    # (g) BYOK_ENABLED = "true" và (h) min_instance_count = 0 cho cả hai service.
    interviewer_body = _find_resource(app_resources, "google_cloud_run_v2_service", "interviewer")
    byok_re = re.compile(
        r'\benv\s*\{[^}]*\bname\s*=\s*"BYOK_ENABLED"[^}]*\bvalue\s*=\s*"true"',
        re.DOTALL,
    )
    for svc_name, svc_body in (("interviewer", interviewer_body), ("evaluator", evaluator_body)):
        assert byok_re.search(svc_body), f"Service {svc_name} phải đặt BYOK_ENABLED='true'"
        assert re.search(r"\bmin_instance_count\s*=\s*0\b", svc_body), (
            f"Service {svc_name} phải đặt min_instance_count = 0"
        )


def test_terraform_tfvars_examples_placeholders_and_gitignore_rules() -> None:
    """tfvars.example chỉ chứa placeholder; .gitignore chặn state, tfvars và .firebaserc."""
    example_paths = (
        INFRA_DIR / "envs" / "staging" / "terraform.tfvars.example",
        INFRA_DIR / "envs" / "prod" / "terraform.tfvars.example",
        INFRA_DIR / "bootstrap" / "terraform.tfvars.example",
    )
    for path in example_paths:
        assert path.is_file(), f"Thiếu file {path}"
        content = path.read_text(encoding="utf-8")
        project_match = re.search(r'^\s*project_id\s*=\s*"([^"]+)"', content, flags=re.MULTILINE)
        assert project_match is not None, f"{path} thiếu project_id"
        assert project_match.group(1).startswith("example-"), (
            f"{path} phải dùng placeholder example-*, hiện là {project_match.group(1)!r}"
        )
        for marker in ("AIza", "gsk_", "sk-", "-----BEGIN"):
            assert marker not in content, f"{path} chứa chuỗi nhạy cảm {marker!r}"

    assert GITIGNORE_PATH.is_file(), f"Thiếu file {GITIGNORE_PATH}"
    lines = [
        line.strip()
        for line in GITIGNORE_PATH.read_text(encoding="utf-8").splitlines()
        if line.strip() and not line.strip().startswith("#")
    ]
    for required_rule in (
        "*.tfstate",
        ".terraform/",
        "*.tfvars",
        "!*.tfvars.example",
        ".firebaserc",
    ):
        assert required_rule in lines, f".gitignore thiếu quy tắc {required_rule!r}"
    assert lines.index("*.tfvars") < lines.index("!*.tfvars.example")


def test_terraform_fmt_check_when_cli_available() -> None:
    """Chạy `terraform fmt -check -recursive infra/` nếu máy có sẵn CLI terraform."""
    tf_bin = shutil.which("terraform")
    if tf_bin is None:
        pytest.skip("Máy không cài terraform CLI; bỏ qua kiểm tra terraform fmt.")
    result = subprocess.run(
        [tf_bin, "fmt", "-check", "-recursive", "infra/"],
        capture_output=True,
        text=True,
        cwd=PROJECT_ROOT,
        check=False,
    )
    assert result.returncode == 0, result.stdout + result.stderr


def _tf_number_default(text: str, variable: str) -> int:
    """Đọc `default` kiểu số của một biến Terraform."""
    match = re.search(rf'variable "{variable}" \{{.*?default\s*=\s*(\d+)', text, re.DOTALL)
    assert match is not None, f"Không thấy default của biến {variable}"
    return int(match.group(1))


@pytest.mark.parametrize("env_name", ["staging", "prod"])
def test_terraform_db_connections_fit_f1_micro(env_name: str) -> None:
    """db-f1-micro nhận 25 kết nối: tổng các pool phải chừa 5 cho Cloud SQL và job migrate."""
    module_text = (INFRA_DIR / "modules" / "app_stack" / "variables.tf").read_text("utf-8")
    env_text = (INFRA_DIR / "envs" / env_name / "variables.tf").read_text("utf-8")
    assert re.search(r'variable "sql_tier" \{.*?default\s*=\s*"db-f1-micro"', env_text, re.DOTALL)

    pool = _tf_number_default(module_text, "db_pool_max_size")
    interviewer = _tf_number_default(env_text, "interviewer_max_instances") * pool
    evaluator = _tf_number_default(env_text, "evaluator_max_instances") * pool * 2
    assert interviewer + evaluator <= 20

    for name in ("run_interviewer.tf", "run_evaluator.tf"):
        service = (INFRA_DIR / "modules" / "app_stack" / name).read_text("utf-8")
        assert '"DB_POOL_MAX_SIZE"' in service


def test_terraform_service_hours_power_jobs_are_minimal_and_keep_deletion_promise() -> None:
    """Hẹn giờ tắt database: quyền tối thiểu, đúng giờ, và vẫn giữ cam kết xóa trong 24 giờ."""
    files = _read_tf_files(APP_STACK_DIR)
    texts = {path.name: _strip_hcl_comments(text) for path, text in files.items()}
    hours_text = texts["service_hours.tf"]
    resources = _iter_tf_resources(hours_text)

    role = _find_resource(resources, "google_project_iam_custom_role", "sql_power")
    permissions = re.search(r"permissions\s*=\s*\[([^\]]*)\]", role)
    assert permissions is not None
    assert set(re.findall(r'"([^"]+)"', permissions.group(1))) == {
        "cloudsql.instances.get",
        "cloudsql.instances.update",
    }

    job = _find_resource(resources, "google_cloud_scheduler_job", "sql_power")
    assert '"PATCH"' in job
    assert "https://sqladmin.googleapis.com/v1/projects/" in job
    assert "oauth_token" in job
    assert "activationPolicy = each.value.policy" in job

    # Hạn phiên bằng đúng số giờ mở cửa: hạn phiên + giờ đóng cửa = 24.
    assert re.search(r"session_ttl_hours\s*=\s*local\.close_hour - local\.open_hour", hours_text)
    for name in ("run_interviewer.tf", "run_evaluator.tf"):
        assert re.search(
            r'"SESSION_TTL_HOURS"\s*value\s*=\s*tostring\(local\.session_ttl_hours\)', texts[name]
        )
    assert "SERVICE_OPEN_HOUR" in texts["run_interviewer.tf"]
    assert "SERVICE_CLOSE_HOUR" in texts["run_interviewer.tf"]
    assert re.search(r"schedule\s*=\s*local\.sweep_schedule", texts["tasks_scheduler.tf"])

    # Apply ban ngày không được ghi đè trạng thái bật/tắt do Scheduler đặt.
    instance = _find_resource(
        _iter_tf_resources(texts["sql.tf"]), "google_sql_database_instance", "main"
    )
    assert "ignore_changes = [settings[0].activation_policy]" in instance


@pytest.mark.parametrize("env_name", ["staging", "prod"])
def test_terraform_service_hours_default_8_to_24(env_name: str) -> None:
    """Hai môi trường mở cửa 8h đến 24h theo quyết định của chủ dự án."""
    env_text = (INFRA_DIR / "envs" / env_name / "variables.tf").read_text("utf-8")
    assert _tf_number_default(env_text, "service_open_hour") == 8
    assert _tf_number_default(env_text, "service_close_hour") == 24
