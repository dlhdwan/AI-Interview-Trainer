# Quy ước code – AI Interview Trainer

Định dạng và lint do `ruff` ép (cấu hình trong `pyproject.toml`). File này ghi những gì `ruff` không ép được.

## Ngôn ngữ
- Tên biến, hàm, class, module: tiếng Anh.
- Comment, docstring, thông báo lỗi cho người dùng: tiếng Việt.

## Cấu trúc
- Python 3.12. Bắt buộc type hint cho mọi hàm public.
- Dữ liệu có cấu trúc dùng Pydantic model, không truyền `dict` tự do giữa các module.
- Đường dẫn dùng `pathlib.Path`, tính từ gốc repo qua `src/core/config.py`, không viết đường dẫn tuyệt đối.
- Mọi cấu hình (model, khóa API, đường dẫn, ngưỡng) đọc qua `src/core/config.py` (`pydantic-settings`, khóa API dùng `SecretStr`) từ biến môi trường. Không hard-code khóa API.
- Mọi lời gọi LLM/STT đi qua port trong `src/ports/` (`LLMClient`, `SpeechToText`); không gọi SDK của provider trực tiếp từ code agent.
- Hàm ngắn, một việc. Hàm dài quá ~50 dòng thì tách.
- Trước khi viết tiện ích mới, tìm xem trong `src/` đã có chưa.

## Lỗi và log
- Không dùng `print` trong `src/`; dùng `logging.getLogger(__name__)`.
- Log chỉ chứa ID phiên và số liệu kỹ thuật (độ trễ, số lượng, mã lỗi). Không log nội dung JD, CV, transcript, rubric.
- Lỗi nghiệp vụ dùng exception riêng của dự án, không nuốt lỗi bằng `except Exception: pass`.

## Test
- Test nằm trong `tests/`, tên `test_<module>.py`, dùng pytest.
- Chỉ dùng dữ liệu giả. Không gọi API thật trong test (mock hoặc đánh dấu `@pytest.mark.integration`).
- Mỗi test kiểm một hành vi, tên test mô tả hành vi đó.

## Cô lập rubric
- Mọi dữ liệu gửi sang Agent 2 và mọi API response phải đi qua model payload công khai trong `src/schemas/public.py`. Không truyền object rubric niêm phong (`src/schemas/sealed.py`) ra ngoài vùng Agent 1.
- `src/schemas/sealed.py` và `retriever.py` chỉ được import trong `src/agent1_evaluator/`, `src/worker/` và adapter của database `sealed`. Luật cấm import của ruff (TID251) ép điều này.
