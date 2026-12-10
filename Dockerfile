# Một image dùng chung cho `interviewer` và `evaluator` (compose chỉ định lệnh chạy).
# Không đóng `.env`, `data/` hay index RAG vào image: index mount chỉ-đọc cho `evaluator`.

# --- Stage build: cài dependency sản phẩm (không có nhóm dev) vào /app/.venv ---
FROM python:3.12-slim AS build

COPY --from=ghcr.io/astral-sh/uv:0.13.7 /uv /uvx /usr/local/bin/

ENV UV_LINK_MODE=copy \
    UV_COMPILE_BYTECODE=1 \
    UV_PYTHON_DOWNLOADS=never

WORKDIR /app

COPY pyproject.toml uv.lock ./
RUN --mount=type=cache,target=/root/.cache/uv \
    uv sync --frozen --no-dev --no-install-project

COPY src/ ./src/
COPY scripts/__init__.py scripts/_common.py scripts/migrate.py ./scripts/
COPY migrations/ ./migrations/

# --- Stage runtime: chỉ mang .venv và mã nguồn, chạy bằng user không phải root ---
FROM python:3.12-slim AS runtime

RUN groupadd --system --gid 10001 app \
    && useradd --system --uid 10001 --gid 10001 --no-create-home --shell /usr/sbin/nologin app

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PATH=/app/.venv/bin:$PATH

WORKDIR /app

# Mã nguồn, .venv và migrations do root sở hữu, uid 10001 chỉ đọc được; chỉ thư mục cache bên dưới ghi được.
COPY --from=build /app/.venv ./.venv
COPY --from=build /app/src ./src
COPY --from=build /app/scripts ./scripts
COPY --from=build /app/migrations ./migrations
COPY --from=build /app/pyproject.toml /app/uv.lock ./

RUN mkdir -p /app/data/cache/fastembed && chown -R 10001:10001 /app/data/cache

USER 10001
