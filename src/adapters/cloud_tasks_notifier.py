"""Notifier dùng Cloud Tasks (GCP): tạo một tác vụ HTTP rỗng để Cloud Tasks gọi `evaluator`.

Mỗi lần `interviewer` thêm job, adapter gọi REST `tasks.create` của Cloud Tasks. Tác vụ POST tới
`{evaluator_internal_url}/internal/tasks/drain` kèm OIDC token của một service account; body chỉ là
`{}` vì `evaluator` tự lấy job đến hạn từ bảng `jobs` (không có session_id, JD, CV hay rubric trên
đường truyền, trong tên tác vụ hay trong log của Cloud Tasks).

Access token để gọi API lấy từ metadata server của Cloud Run (không kéo `google-auth` hay gRPC),
cache tới gần hết hạn. Token không bao giờ vào log.
"""

import base64
import copy
import time
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime, timedelta
from typing import Any, Final

import httpx

from src.core.config import Settings
from src.core.errors import ExternalProviderError
from src.ports.task_queue import JobRequest

_CLOUD_TASKS_API: Final = "https://cloudtasks.googleapis.com/v2"
_METADATA_TOKEN_URL: Final = (
    "http://metadata.google.internal/computeMetadata/v1/instance/service-accounts/default/token"
)
_METADATA_HEADERS: Final = {"Metadata-Flavor": "Google"}
_REQUEST_TIMEOUT_SECONDS: Final = 5.0
_TOKEN_EXPIRY_MARGIN_SECONDS: Final = 60.0
_DRAIN_PATH: Final = "/internal/tasks/drain"
_EMPTY_JSON_BODY_B64: Final = base64.b64encode(b"{}").decode("ascii")


def format_schedule_time(moment: datetime) -> str:
    """Đổi mốc thời gian sang RFC3339 UTC (`2026-12-10T10:00:00Z`), làm tròn lên tới giây.

    Làm tròn lên để tác vụ không bao giờ chạy sớm hơn mốc `run_after` của job. Giá trị không có
    múi giờ được coi là UTC.
    """
    aware = moment if moment.tzinfo is not None else moment.replace(tzinfo=UTC)
    utc = aware.astimezone(UTC)
    if utc.microsecond:
        utc = utc.replace(microsecond=0) + timedelta(seconds=1)
    return utc.strftime("%Y-%m-%dT%H:%M:%SZ")


AccessTokenProvider = Callable[[], Awaitable[str]]


class MetadataServerTokenProvider:
    """Lấy access token của service account mặc định từ metadata server, cache tới gần hết hạn."""

    def __init__(
        self,
        client: httpx.AsyncClient,
        *,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._client = client
        self._clock = clock
        self._token: str | None = None
        self._expires_at = 0.0

    async def __call__(self) -> str:
        """Trả token còn hạn (lấy mới nếu sắp hết). Lỗi thì raise `ExternalProviderError`."""
        now = self._clock()
        if self._token is not None and now < self._expires_at:
            return self._token
        try:
            response = await self._client.get(_METADATA_TOKEN_URL, headers=_METADATA_HEADERS)
            response.raise_for_status()
            payload: Any = response.json()
            token = str(payload["access_token"])
            expires_in = float(payload.get("expires_in", 0))
        except (httpx.HTTPError, ValueError, KeyError, TypeError) as exc:
            raise ExternalProviderError(
                "Không lấy được access token từ metadata server.", code="tasks_token_error"
            ) from exc
        self._token = token
        self._expires_at = now + max(expires_in - _TOKEN_EXPIRY_MARGIN_SECONDS, 0.0)
        return token


class CloudTasksNotifier:
    """Tạo tác vụ Cloud Tasks đánh thức `evaluator` mỗi khi có job mới."""

    def __init__(
        self,
        *,
        project: str,
        location: str,
        queue: str,
        evaluator_url: str,
        oidc_service_account: str,
        client: httpx.AsyncClient | None = None,
        token_provider: AccessTokenProvider | None = None,
    ) -> None:
        self._client = client or httpx.AsyncClient(timeout=_REQUEST_TIMEOUT_SECONDS)
        self._token_provider: AccessTokenProvider = token_provider or MetadataServerTokenProvider(
            self._client
        )
        self._tasks_url = (
            f"{_CLOUD_TASKS_API}/projects/{project}/locations/{location}/queues/{queue}/tasks"
        )
        base = evaluator_url.rstrip("/")
        self._task_body: dict[str, Any] = {
            "task": {
                "httpRequest": {
                    "httpMethod": "POST",
                    "url": f"{base}{_DRAIN_PATH}",
                    "headers": {"Content-Type": "application/json"},
                    "body": _EMPTY_JSON_BODY_B64,
                    "oidcToken": {
                        "serviceAccountEmail": oidc_service_account,
                        "audience": base,
                    },
                }
            }
        }

    async def notify(self, job: JobRequest, *, not_before: datetime | None = None) -> None:
        """Tạo tác vụ Cloud Tasks; lỗi mạng hoặc HTTP thì raise `ExternalProviderError`.

        Có `not_before` thì đặt `task.scheduleTime` để Cloud Tasks chỉ gọi `evaluator` từ mốc đó.

        Không log tại đây: `notify_safely` ghi một cảnh báo (loại job, mã lỗi). `provider_status`
        của lỗi mang mã HTTP của Cloud Tasks (nếu có).
        """
        token = await self._token_provider()
        body = self._task_body
        if not_before is not None:
            body = copy.deepcopy(body)
            body["task"]["scheduleTime"] = format_schedule_time(not_before)
        try:
            response = await self._client.post(
                self._tasks_url,
                json=body,
                headers={"Authorization": f"Bearer {token}"},
                timeout=_REQUEST_TIMEOUT_SECONDS,
            )
        except httpx.HTTPError as exc:
            raise ExternalProviderError(
                "Không tạo được tác vụ Cloud Tasks.", code="tasks_notify_error"
            ) from exc
        if response.status_code >= 400:
            error = ExternalProviderError(
                "Cloud Tasks từ chối tạo tác vụ.", code="tasks_notify_error"
            )
            error.provider_status = response.status_code
            raise error

    async def close(self) -> None:
        """Đóng client HTTP."""
        await self._client.aclose()


def build_cloud_tasks_notifier(settings: Settings) -> CloudTasksNotifier:
    """Dựng notifier từ cấu hình (đã được `Settings` kiểm đủ trường khi `cloud_tasks`)."""
    assert settings.cloud_tasks_project is not None
    assert settings.cloud_tasks_queue is not None
    assert settings.evaluator_internal_url is not None
    assert settings.cloud_tasks_oidc_service_account is not None
    return CloudTasksNotifier(
        project=settings.cloud_tasks_project,
        location=settings.cloud_tasks_location,
        queue=settings.cloud_tasks_queue,
        evaluator_url=settings.evaluator_internal_url,
        oidc_service_account=settings.cloud_tasks_oidc_service_account,
    )
