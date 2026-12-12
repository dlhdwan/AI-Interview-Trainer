# Hai image từ một Dockerfile (chọn bằng `--target`, compose và CI đều chỉ định rõ):
# - `interviewer`: chỉ dependency lõi (FastAPI, Agent 2, đọc CV...). Không có fastembed, onnxruntime,
#   numpy hay rank-bm25 nên nhỏ hơn nhiều và không thể nạp được retriever/Agent 1.
# - `evaluator`: thêm extra `evaluator` (embedding local, RAG). Mặc định chạy vòng lặp worker
#   (`python -m src.worker.main`); trên Cloud Run đổi lệnh thành
#   `uvicorn src.worker.http_app:app --host 0.0.0.0 --port 8080`.
# Không đóng `.env`, `data/` hay index RAG vào image: index mount chỉ-đọc cho `evaluator`.
# Target cuối cùng là `evaluator` nên `docker build .` không kèm `--target` ra image evaluator.

# --- Nền cho hai stage build: uv và file khai báo dependency ---
FROM python:3.12-slim AS build-base

COPY --from=ghcr.io/astral-sh/uv:0.13.7 /uv /uvx /usr/local/bin/

ENV UV_LINK_MODE=copy \
    UV_COMPILE_BYTECODE=1 \
    UV_PYTHON_DOWNLOADS=never

WORKDIR /app

COPY pyproject.toml uv.lock ./

# --- Build interviewer: chỉ dependency lõi (không nhóm dev, không extra) ---
FROM build-base AS build-interviewer

RUN --mount=type=cache,target=/root/.cache/uv \
    uv sync --frozen --no-dev --no-install-project

COPY src/ ./src/
COPY scripts/__init__.py scripts/_common.py scripts/migrate.py ./scripts/
COPY migrations/ ./migrations/

# --- Build evaluator: dependency lõi và extra `evaluator` ---
FROM build-base AS build-evaluator

RUN --mount=type=cache,target=/root/.cache/uv \
    uv sync --frozen --no-dev --extra evaluator --no-install-project

COPY src/ ./src/
COPY scripts/__init__.py scripts/_common.py scripts/migrate.py ./scripts/
COPY migrations/ ./migrations/

# --- Nền runtime chung: user không phải root và biến môi trường ---
FROM python:3.12-slim AS runtime-base

RUN groupadd --system --gid 10001 app \
    && useradd --system --uid 10001 --gid 10001 --no-create-home --shell /usr/sbin/nologin app

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PATH=/app/.venv/bin:$PATH

WORKDIR /app

# --- Target interviewer: mã nguồn, .venv và migrations do root sở hữu, uid 10001 chỉ đọc ---
FROM runtime-base AS interviewer

COPY --from=build-interviewer /app/.venv ./.venv
COPY --from=build-interviewer /app/src ./src
COPY --from=build-interviewer /app/scripts ./scripts
COPY --from=build-interviewer /app/migrations ./migrations
COPY --from=build-interviewer /app/pyproject.toml /app/uv.lock ./

USER 10001

# --- Target evaluator: như trên, thêm thư mục cache model embedding (chỉ chỗ này ghi được) ---
FROM runtime-base AS evaluator

COPY --from=build-evaluator /app/.venv ./.venv
COPY --from=build-evaluator /app/src ./src
COPY --from=build-evaluator /app/scripts ./scripts
COPY --from=build-evaluator /app/migrations ./migrations
COPY --from=build-evaluator /app/pyproject.toml /app/uv.lock ./

RUN mkdir -p /app/data/cache/fastembed && chown -R 10001:10001 /app/data/cache

USER 10001
