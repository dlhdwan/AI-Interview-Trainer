# AI Interview Trainer

Hệ thống mô phỏng phỏng vấn kỹ thuật AI/ML (mức Intern / Fresher) sử dụng kiến trúc **2 AI Agent cô lập ngữ cảnh** (*Context-Isolated 2-Agent Architecture*) và **Agentic RAG**.

> **Trạng thái hiện tại:** Đã hoàn thành khung dự án cơ bản (`pyproject.toml`, `src/core/`, cấu hình `ruff` kiểm soát ranh giới import và CI). Data pipeline và mã nguồn các agent đang được triển khai từng giai đoạn.

## Kiến trúc cốt lõi: Cô lập ngữ cảnh giữa 2 Agent

- **Agent 1 (`Planner, Rubric & Evaluator`):** Phân tích JD và CV (đã ẩn PII; dự án và kỹ năng lấy từ CV), tra cứu ngân hàng câu hỏi (`interview_bank/`) qua RAG, lập kế hoạch 6 giai đoạn và tạo **rubric niêm phong theo chủ đề** (`core_technical_truth`, `common_misconceptions_traps`, `must_have_keys`). Sau buổi phỏng vấn, mở niêm phong rubric để chấm điểm theo từng chủ đề có trích dẫn bằng chứng.
- **Agent 2 (`Isolated Interviewer & Prober`):** Phỏng vấn trực tiếp qua 6 giai đoạn (hỏi xoáy tối đa 2 lượt/câu chính) và chỉ nhận payload công khai — **không bao giờ thấy rubric hay truy cập retriever**. Ranh giới này được bảo vệ ở nhiều tầng, bắt đầu từ luật cấm import (`TID251` / `TID252`) của `ruff`.

## Đầu vào của ứng viên

Form tạo phiên chỉ còn **JD** và **CV** (cộng chọn ngôn ngữ cho phần HR và phần kỹ thuật, và ô đồng ý); dự án và kỹ năng lấy hết từ CV.

- CV nhận 3 định dạng, nhận diện theo nội dung file (không tin đuôi file): **PDF có lớp chữ**, **Word `.docx`**, **LaTeX `.tex`** (một file UTF-8; lệnh `\input` file con không được hỗ trợ). Tối đa 5 MB.
- CV chỉ xử lý trong RAM, không ghi đĩa. Bản scan, `.doc` đời cũ, file hỏng hoặc không có dự án kỹ thuật nào thì API trả lỗi 422 ngay (mã `cv_*`) để gửi lại.
- Chạy thử bằng CLI: `uv run python -m scripts.run_interview --jd jd.txt --cv cv.pdf` (hoặc `--fake`).
- Thư viện đọc CV: `PyMuPDF` (PDF, AGPL-3.0), `python-docx` (MIT), `pylatexenc` (MIT).

## Thiết lập môi trường (Quick Start)

Yêu cầu **Python 3.12** và **uv**.

```bash
# 1. Đồng bộ môi trường ảo và dependencies từ uv.lock
uv sync --frozen

# 2. Tạo file biến môi trường cục bộ (tùy chọn khi phát triển)
cp .env.example .env
```

## Kiểm tra chất lượng code

```bash
# Kiểm tra lint và luật cấm import rubric (TID251 / TID252)
uv run ruff check .

# Kiểm tra định dạng code
uv run ruff format --check .

# Chạy toàn bộ unit test (không gọi API thật)
uv run pytest -m "not integration"

# Quét lỗ hổng bảo mật trong dependencies
uv run pip-audit
```

## Tài liệu dự án

- [AI_Interview_Trainer_Blueprint.md](AI_Interview_Trainer_Blueprint.md) — Thiết kế sản phẩm và quy trình phỏng vấn 6 giai đoạn (nguồn sự thật duy nhất).
- [docs/TECHNICAL_DESIGN.md](docs/TECHNICAL_DESIGN.md) — Cơ chế GenAI từng bước (RAG, ẩn PII, chấm điểm, mini-eval).
- [docs/deployment.md](docs/deployment.md) — Kiến trúc chạy local bằng docker compose (`interviewer` + `evaluator` + PostgreSQL), bảo mật, và phương án deploy lên AWS hoặc GCP (chưa chốt).
- [docs/quy_uoc_du_an.md](docs/quy_uoc_du_an.md) — Quy ước môi trường, cấu trúc và quy trình Git.
- [docs/STYLE.md](docs/STYLE.md) — Quy ước viết code Python và kiểm thử.
- [docs/security_checklist.md](docs/security_checklist.md) — Checklist bảo mật trước khi merge.
