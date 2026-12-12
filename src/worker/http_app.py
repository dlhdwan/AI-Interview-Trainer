"""Ứng dụng HTTP của `evaluator` trên Cloud Run (thay cho vòng lặp `python -m src.worker.main`).

Cloud Run chỉ giữ CPU khi đang có request, nên `evaluator` không chạy nền được. Thay vào đó:
- `POST /internal/tasks/drain`: Cloud Tasks gọi mỗi khi `interviewer` thêm job; xử lý tối đa
  `WORKER_HTTP_MAX_JOBS` job đến hạn rồi trả lời. Body bị bỏ qua (tín hiệu rỗng, không có JD/CV).
- `POST /internal/sweep`: Cloud Scheduler gọi định kỳ; dọn dữ liệu hết hạn, đặt lại job treo rồi
  xử lý nốt job đến hạn (gồm job retry có `run_after` ở tương lai mà Cloud Tasks không biết).
- `GET /healthz`: kiểm tra sống, không cần xác thực (probe của Cloud Run không mang token).

Ranh giới thời gian: mỗi request phải xong trong timeout của Cloud Run (mặc định 300 giây; một job
`plan` hoặc `score` có thể mất cả phút) nên `WORKER_HTTP_MAX_JOBS` mặc định chỉ 5. Request bị cắt
giữa chừng thì job `running` sẽ được `requeue_stale` đặt lại ở lần quét sau, không mất job.

Xác thực: lớp chính là Cloud Run IAM (`roles/run.invoker` cho service account của Cloud Tasks và
Cloud Scheduler, ingress chỉ nội bộ) ở tầng hạ tầng. Kiểm tra header `Authorization: Bearer` ở đây
CHỈ là lớp phòng thủ nhẹ (cấu hình IAM sai thành "cho mọi người gọi" thì request không có header bị
chặn), không kiểm chữ ký token và không thay thế IAM.

Ứng dụng này không có CORS, không bật tài liệu OpenAPI, và không bao giờ trả chi tiết lỗi.
"""

import logging
import time
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from typing import Final

from fastapi import Depends, FastAPI, HTTPException, Request
from starlette.exceptions import HTTPException as StarletteHTTPException
from starlette.responses import JSONResponse, Response

from src.core.config import Settings, get_settings
from src.core.logging import configure_logging
from src.worker.handlers import WorkerDeps
from src.worker.main import build_worker_deps, drain, sweep

logger = logging.getLogger(__name__)

_BEARER_PREFIX: Final = "bearer "
_UNMATCHED_ROUTE: Final = "unmatched"
_INTERNAL_ERROR_BODY: Final = {"error": "internal_error"}


def _require_bearer(request: Request) -> None:
    """Lớp phòng thủ nhẹ: request nội bộ phải mang `Authorization: Bearer ...`.

    Cloud Run IAM đã xác thực và chuyển nguyên header này tới container. Hàm chỉ kiểm có header
    đúng dạng, không phải xác thực chính. Chỉ bỏ qua ở `development` (máy local, test), còn
    `staging` và `production` đều bắt buộc.
    """
    settings: Settings = request.app.state.settings
    if settings.app_env == "development":
        return
    header = request.headers.get("authorization", "")
    if not header.lower().startswith(_BEARER_PREFIX) or not header[len(_BEARER_PREFIX) :].strip():
        raise HTTPException(status_code=401)


def _get_deps(request: Request) -> WorkerDeps:
    """Lấy `WorkerDeps` đã dựng trong lifespan."""
    deps: WorkerDeps | None = request.app.state.deps
    if deps is None:
        raise HTTPException(status_code=503)
    return deps


async def _log_request(
    request: Request, call_next: Callable[[Request], Awaitable[Response]]
) -> Response:
    """Ghi một dòng log mỗi request: route mẫu, mã trạng thái, độ trễ (không path thô hay body)."""
    started = time.perf_counter()
    status = 500
    try:
        response = await call_next(request)
        status = response.status_code
        return response
    finally:
        route = getattr(request.scope.get("route"), "path", _UNMATCHED_ROUTE)
        logger.info(
            "worker_http_request",
            extra={
                "event": "worker_http_request",
                "route": route,
                "status": status,
                "latency_ms": round((time.perf_counter() - started) * 1000),
            },
        )


async def _handle_unexpected(request: Request, exc: Exception) -> JSONResponse:
    """Lỗi chưa lường trước: chỉ ghi tên lớp lỗi và trả 500 chung (Cloud Tasks sẽ thử lại)."""
    logger.error(
        "worker_http_error",
        extra={"event": "worker_http_error", "error_code": type(exc).__name__},
    )
    return JSONResponse(_INTERNAL_ERROR_BODY, status_code=500)


async def _handle_http_exception(request: Request, exc: Exception) -> JSONResponse:
    """Lỗi HTTP (401, 404, 405...) trả mã trạng thái kèm body chung, không phản chiếu gì."""
    status = exc.status_code if isinstance(exc, StarletteHTTPException) else 500
    return JSONResponse({"error": f"http_{status}"}, status_code=status)


def create_worker_app(
    *, settings: Settings | None = None, deps: WorkerDeps | None = None
) -> FastAPI:
    """Dựng ứng dụng. `deps=None` thì lifespan tự dựng kết nối thật và đóng khi tắt."""
    resolved = deps.settings if deps is not None else (settings or get_settings())

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        owned: WorkerDeps | None = None
        if app.state.deps is None:
            configure_logging(resolved.log_level)
            owned = await build_worker_deps(resolved)
            app.state.deps = owned
            logger.info("worker_http_started", extra={"event": "worker_http_started"})
        try:
            yield
        finally:
            if owned is not None:
                await owned.notifier.close()
                await owned.sessions.close()
                await owned.sealed.close()
                logger.info("worker_http_stopped", extra={"event": "worker_http_stopped"})

    app = FastAPI(
        title="AI Interview Trainer Evaluator",
        lifespan=lifespan,
        docs_url=None,
        redoc_url=None,
        openapi_url=None,
    )
    app.state.settings = resolved
    app.state.deps = deps
    app.add_exception_handler(StarletteHTTPException, _handle_http_exception)
    app.add_exception_handler(Exception, _handle_unexpected)
    app.middleware("http")(_log_request)

    @app.get("/healthz")
    async def healthz() -> dict[str, str]:
        """Kiểm tra sống (không xác thực, không chạm database)."""
        return {"status": "ok"}

    @app.post("/internal/tasks/drain", dependencies=[Depends(_require_bearer)])
    async def drain_tasks(request: Request) -> dict[str, int]:
        """Xử lý các job đến hạn (tối đa `worker_http_max_jobs`); bỏ qua body của request."""
        worker_deps = _get_deps(request)
        processed = await drain(worker_deps, max_jobs=resolved.worker_http_max_jobs)
        logger.info("drain: processed=%d", processed, extra={"event": "drain"})
        return {"processed": processed}

    @app.post("/internal/sweep", dependencies=[Depends(_require_bearer)])
    async def sweep_and_drain(request: Request) -> dict[str, int | None]:
        """Dọn dữ liệu hết hạn, đặt lại job treo rồi xử lý job đến hạn. Chỉ trả số đếm."""
        worker_deps = _get_deps(request)
        stats = await sweep(worker_deps)
        processed = await drain(worker_deps, max_jobs=resolved.worker_http_max_jobs)
        logger.info("drain: processed=%d", processed, extra={"event": "drain"})
        return {
            "sessions_purged": stats.sessions_purged,
            "rubrics_purged": stats.rubrics_purged,
            "orphans_deleted": stats.orphans_deleted,
            "stale_requeued": stats.stale_requeued,
            "processed": processed,
        }

    return app


app: FastAPI = create_worker_app()
