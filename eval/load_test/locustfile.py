"""Load test vòng đời một phiên phỏng vấn bằng locust (chỉ chạy với LLM/STT giả).

Chạy độc lập, không import `src`:
    uv run --group eval locust -f eval/load_test/locustfile.py

Mỗi người dùng ảo lặp lại: lấy cấu hình, tạo phiên (JD và CV mẫu), chờ lập kế hoạch tới `ready`,
bắt đầu, trả lời từng câu, kết thúc nếu cần, chờ báo cáo rồi xóa phiên. Phải bật compose bằng
`docker-compose.loadtest.yml` (provider `fake`); JD/CV mẫu phải đúng nội dung `sample_jd.txt` và
`sample_cv.tex` vì đầu ra mẫu của LLM giả trích dẫn đúng hai văn bản đó.

Biến môi trường (đều tùy chọn):
- `LOADTEST_HOST`: địa chỉ gốc, mặc định `http://localhost:8080` (qua nginx của frontend).
- `LOADTEST_ORIGIN`: giá trị header `Origin`, phải nằm trong `ALLOWED_ORIGINS` (mặc định = host).
- `LOADTEST_MAX_ANSWERS`: số lượt trả lời tối đa mỗi phiên (mặc định 8; phiên mẫu có 6 câu).
- `LOADTEST_READY_TIMEOUT` / `LOADTEST_REPORT_TIMEOUT`: số giây chờ `ready` / chờ báo cáo
  (mặc định 180).
- `LOADTEST_POLL_SECONDS`: khoảng nghỉ giữa các lần hỏi trạng thái (mặc định 1.0).
- `LOADTEST_THINK_SECONDS`: thời gian "suy nghĩ" trung bình trước mỗi câu trả lời (mặc định 1.0).

Mã trạng thái 429 (giới hạn theo IP) và 503 (phòng chờ đầy hoặc hệ thống tạm ngừng) khi tạo phiên
là hành vi đúng của hệ thống: được tính là thành công và ghi riêng ở dòng `EXPECTED`.
"""

import os
import random
import time
from pathlib import Path
from typing import Any

from locust import HttpUser, between, task

_HERE = Path(__file__).resolve().parent
_HOST = os.environ.get("LOADTEST_HOST", "http://localhost:8080")
_ORIGIN = os.environ.get("LOADTEST_ORIGIN", _HOST)
_MAX_ANSWERS = int(os.environ.get("LOADTEST_MAX_ANSWERS", "8"))
_READY_TIMEOUT = float(os.environ.get("LOADTEST_READY_TIMEOUT", "180"))
_REPORT_TIMEOUT = float(os.environ.get("LOADTEST_REPORT_TIMEOUT", "180"))
_POLL_SECONDS = float(os.environ.get("LOADTEST_POLL_SECONDS", "1.0"))
_THINK_SECONDS = float(os.environ.get("LOADTEST_THINK_SECONDS", "1.0"))

_API = "/api/v1"
_SESSION_URL_NAME = f"{_API}/sessions/[id]"
# Hành vi đúng của hệ thống khi quá tải: 429 giới hạn theo IP, 503 phòng chờ đầy hoặc tạm ngừng.
_EXPECTED_BACKPRESSURE = frozenset({429, 503})
_ANSWER_TEXT = (
    "Em chia dữ liệu thành tập huấn luyện và tập kiểm thử trước khi chuẩn hóa, "
    "để tránh rò rỉ thông tin từ tập kiểm thử vào mô hình."
)
_TERMINAL_FAILED = "failed"


def _json(response: Any) -> dict[str, Any]:
    """Đọc body JSON dạng object; body hỏng hoặc không phải object thì trả dict rỗng."""
    try:
        body = response.json()
    except ValueError:
        return {}
    return body if isinstance(body, dict) else {}


class InterviewUser(HttpUser):
    """Một ứng viên ảo chạy trọn vòng đời phiên rồi nghỉ ngắn trước phiên kế tiếp."""

    host = _HOST
    wait_time = between(1, 3)

    def on_start(self) -> None:
        """Nạp JD/CV mẫu và đặt header `Origin` (API chặn POST/DELETE thiếu Origin hợp lệ)."""
        self._jd = (_HERE / "sample_jd.txt").read_text(encoding="utf-8")
        self._cv = (_HERE / "sample_cv.tex").read_bytes()
        self.client.headers["Origin"] = _ORIGIN

    @task
    def interview_lifecycle(self) -> None:
        """Một vòng đời: config, tạo phiên, chờ ready, start, trả lời, finish, báo cáo, xóa."""
        self.client.cookies.clear()  # mỗi phiên một cookie riêng
        self.client.get(f"{_API}/config", name=f"{_API}/config")
        session_id = self._create_session()
        if session_id is None:
            return
        try:
            if not self._wait_ready(session_id):
                return
            question = self._start(session_id)
            if question is None:
                return
            status = self._answer_loop(session_id, question)
            if status is None:
                return
            if status == "interviewing" and not self._finish(session_id):
                return
            self._wait_report(session_id)
        finally:
            self._delete(session_id)

    # ----------------------------------------------------------------------------------------
    # Từng bước của vòng đời
    # ----------------------------------------------------------------------------------------

    def _create_session(self) -> str | None:
        """POST /sessions (multipart); 202 trả ID phiên, 429/503 là phản ứng đúng khi quá tải."""
        form = {
            "jd": self._jd,
            "technical_language": random.choice(("vi", "en")),
            "hr_language": "en",
            "consent": "true",
        }
        files = {"cv": ("cv.tex", self._cv, "application/x-tex")}
        with self.client.post(
            f"{_API}/sessions", data=form, files=files, name=f"{_API}/sessions", catch_response=True
        ) as response:
            if response.status_code == 202:
                session_id = _json(response).get("session_id")
                if isinstance(session_id, str) and session_id:
                    response.success()
                    return session_id
                response.failure("202 nhưng thiếu session_id")
            elif response.status_code in _EXPECTED_BACKPRESSURE:
                response.success()
                self._record(
                    "EXPECTED", f"create_session_{response.status_code}", 0.0, exception=None
                )
            else:
                response.failure(f"HTTP {response.status_code}")
        return None

    def _wait_ready(self, session_id: str) -> bool:
        """Hỏi trạng thái tới khi `ready`; `failed` hoặc quá hạn thì tính là lỗi."""
        started = time.monotonic()
        while time.monotonic() - started < _READY_TIMEOUT:
            with self.client.get(
                f"{_API}/sessions/{session_id}", name=_SESSION_URL_NAME, catch_response=True
            ) as response:
                if response.status_code != 200:
                    response.failure(f"HTTP {response.status_code}")
                    return False
                status = _json(response).get("status")
                if status == "ready":
                    response.success()
                    self._record("WAIT", "plan_ready", (time.monotonic() - started) * 1000)
                    return True
                if status == _TERMINAL_FAILED:
                    response.failure("phiên lập kế hoạch thất bại")
                    return False
                response.success()
            time.sleep(_POLL_SECONDS)
        self._record(
            "WAIT",
            "plan_ready",
            (time.monotonic() - started) * 1000,
            exception=TimeoutError("quá hạn chờ ready"),
        )
        return False

    def _start(self, session_id: str) -> dict[str, Any] | None:
        """POST /start, trả câu hỏi đầu tiên."""
        with self.client.post(
            f"{_API}/sessions/{session_id}/start",
            name=f"{_SESSION_URL_NAME}/start",
            catch_response=True,
        ) as response:
            question = _json(response)
            if response.status_code == 200 and isinstance(question.get("turn_id"), str):
                response.success()
                return question
            response.failure(f"HTTP {response.status_code}")
        return None

    def _answer_loop(self, session_id: str, first_question: dict[str, Any]) -> str | None:
        """Trả lời tới khi hết câu hoặc đủ lượt; trả trạng thái cuối, `None` nếu có lỗi."""
        turn_id = str(first_question["turn_id"])
        status = "interviewing"
        for _ in range(_MAX_ANSWERS):
            time.sleep(random.uniform(0.5, 1.5) * _THINK_SECONDS)
            with self.client.post(
                f"{_API}/sessions/{session_id}/answers",
                json={"turn_id": turn_id, "text": _ANSWER_TEXT},
                name=f"{_SESSION_URL_NAME}/answers",
                catch_response=True,
            ) as response:
                body = _json(response)
                if response.status_code != 200:
                    response.failure(f"HTTP {response.status_code}")
                    return None
                response.success()
            status = str(body.get("status", status))
            following = body.get("next")
            if not isinstance(following, dict) or status != "interviewing":
                return status
            turn_id = str(following["turn_id"])
        return status

    def _finish(self, session_id: str) -> bool:
        """POST /finish khi còn đang phỏng vấn (202, hoặc trả nguyên nếu đã chấm)."""
        with self.client.post(
            f"{_API}/sessions/{session_id}/finish",
            name=f"{_SESSION_URL_NAME}/finish",
            catch_response=True,
        ) as response:
            if response.status_code == 202:
                response.success()
                return True
            response.failure(f"HTTP {response.status_code}")
        return False

    def _wait_report(self, session_id: str) -> None:
        """Hỏi GET /report tới khi có (200); 409 `report_not_ready` trong lúc chờ là bình thường."""
        started = time.monotonic()
        while time.monotonic() - started < _REPORT_TIMEOUT:
            with self.client.get(
                f"{_API}/sessions/{session_id}/report",
                name=f"{_SESSION_URL_NAME}/report",
                catch_response=True,
            ) as response:
                if response.status_code == 200:
                    response.success()
                    self._record("WAIT", "report_ready", (time.monotonic() - started) * 1000)
                    return
                if response.status_code == 409:
                    response.success()
                else:
                    response.failure(f"HTTP {response.status_code}")
                    return
            time.sleep(_POLL_SECONDS)
        self._record(
            "WAIT",
            "report_ready",
            (time.monotonic() - started) * 1000,
            exception=TimeoutError("quá hạn chờ báo cáo"),
        )

    def _delete(self, session_id: str) -> None:
        """DELETE phiên để không dồn dữ liệu (job `purge` dọn rubric ở database sealed)."""
        with self.client.delete(
            f"{_API}/sessions/{session_id}", name=_SESSION_URL_NAME, catch_response=True
        ) as response:
            if response.status_code == 202:
                response.success()
            else:
                response.failure(f"HTTP {response.status_code}")

    def _record(
        self,
        kind: str,
        name: str,
        elapsed_ms: float,
        *,
        exception: BaseException | None = None,
    ) -> None:
        """Ghi một dòng thống kê tự đặt (thời gian chờ ready/báo cáo, số lần bị chặn đúng luật)."""
        self.environment.events.request.fire(
            request_type=kind,
            name=name,
            response_time=elapsed_ms,
            response_length=0,
            exception=exception,
            context={},
        )
