# Quy ước dự án – AI Interview Trainer

Tài liệu dùng chung cho mọi công cụ AI (Claude Code, Antigravity...). Thiết kế chi tiết nằm ở `AI_Interview_Trainer_Blueprint.md` (nguồn sự thật duy nhất, viết bằng tiếng Việt). Đọc file đó trước khi viết code. Cơ chế GenAI từng bước ở `docs/TECHNICAL_DESIGN.md`; kiến trúc triển khai, API, bảo mật, scale ở `docs/deployment.md`; quy ước code ở `docs/STYLE.md`; checklist review ở `docs/security_checklist.md`.

## 1. Trạng thái dự án

**Đã có (MVP chạy local):** khung `src/core`, schema công khai/niêm phong (`src/schemas/`), pipeline dữ liệu và kho 64 câu đã duyệt, RAG index (`Xenova/bge-m3` INT8), Agent 1 (`src/agent1_evaluator/`: lập kế hoạch, rubric, chấm điểm, báo cáo), Agent 2 (`src/agent2_interviewer/`), `src/interview_flow.py`, `src/intake/` (đọc CV, ẩn PII), API FastAPI (`src/api/`), worker `evaluator` (`src/worker/`), PostgreSQL + migration, frontend React, `Dockerfile`, `docker-compose.yml`, CI (gitleaks, ruff, pytest, test PostgreSQL, pip-audit, frontend, docker build), chế độ BYOK tùy chọn. `eval/` (gói eval bảo mật: `leakage_test.py`, `pii_leakage_test.py`, `prompt_injection_test.py` chạy `--fake` miễn phí hoặc `--live` bằng Gemini; `load_test/` Locust với provider `fake`; `security/` hướng dẫn OWASP ZAP baseline). Hạ tầng GCP dạng code: `infra/` (Terraform: bootstrap, `modules/app_stack`, `envs/staging`, `envs/prod`), `firebase.json`, adapter Cloud Tasks và endpoint nội bộ `src/worker/http_app.py`, ảnh Docker tách hai target `interviewer`/`evaluator`. **Prod đã chạy** từ 2026-12-13 tại `https://interviewtrainer.web.app`. **Chưa có:** `eval/scoring_consistency.py`, `eval/fairness_test.py`, `eval/stt_benchmark.py`; chưa dựng staging; chưa chạy load test và ZAP trên compose thật. Cấu trúc thư mục dự kiến ở mục 6.2 và thứ tự thực hiện ở mục 7 của `AI_Interview_Trainer_Blueprint.md`. Mục tiêu: sản phẩm deploy cho người dùng thật, ra MVP trước rồi cập nhật dần.

- `docs/archive/AI_Interview_Trainer_Blueprint_v1_backup.md` là bản cũ, chỉ để tham khảo. Chỉ sửa `AI_Interview_Trainer_Blueprint.md`.

## 2. Môi trường

- Python 3.12, virtualenv tại `.venv/` (tạo bằng `uv`); dependency khai báo trong `pyproject.toml` + `uv.lock` (gồm `pymupdf`, `fastembed`, `numpy`). Script chạy từ gốc repo bằng `uv run python -m scripts.<tên>`.
- Windows: kích hoạt bằng `.venv\Scripts\activate` (PowerShell) hoặc `source .venv/Scripts/activate` (Git Bash).
- Quản lý dependency bằng `pyproject.toml` + `uv.lock`: thêm package bằng `uv add <tên>` (dev: `uv add --dev <tên>`), đồng bộ bằng `uv sync`. Không dùng `requirements.txt`.
- Các script trong `data/interview_bank/source_notes_and_images/` (tải ảnh, ghép PDF) cần `Pillow` và `reportlab`. Đây là công cụ thu thập dữ liệu dùng một lần, không thuộc ứng dụng.

## 3. Hệ thống làm gì

Trình mô phỏng phỏng vấn agentic RAG cho vị trí AI/ML intern/fresher. AI hiển thị câu hỏi dạng text, ứng viên trả lời bằng giọng nói (STT). Đầu vào bắt buộc: JD và CV (PDF có lớp chữ, Word .docx hoặc LaTeX .tex, tối đa 5 MB, nhận diện theo nội dung). Dự án và kỹ năng lấy hết từ CV; không còn Project Pitch và ô Skills. CV không đọc được hoặc không có dự án thì API trả 422 ngay (mã `cv_*`), không tạo phiên với hồ sơ rỗng.

## 4. Kiến trúc 2 agent (nguyên tắc bất biến: cô lập ngữ cảnh)

- **Agent 1 – Planner, Rubric & Evaluator:** chạy trước và sau buổi phỏng vấn. Đọc JD và dự án/kỹ năng trích từ CV, tra RAG trên `interview_bank`, tạo `jd_requirements`, `stage_plan` (mục tiêu từng giai đoạn + câu seed), `probe_hints` và **rubric niêm phong theo chủ đề** (`core_technical_truth`, `common_misconceptions_traps`, `must_have_keys`, điểm các key của mỗi chủ đề chuẩn hóa về 10). Sau buổi phỏng vấn, nhận transcript, gán từng cặp hỏi–đáp (kể cả câu hỏi vặn) vào chủ đề rubric và **chấm từng chủ đề riêng**.
- **Agent 2 – Isolated Interviewer:** chạy phỏng vấn trực tiếp qua 6 giai đoạn: Intro + Project, Đào sâu Project, Skills, Technical, Kiểm tra độ phủ JD, Tình huống. Ngôn ngữ hỏi chọn theo hai công tắc `vi`/`en`: phần HR (giai đoạn 1 và 6, `hr_language`, mặc định `en`) và phần kỹ thuật (giai đoạn 2 đến 5, `technical_language`, mặc định `vi`). Hỏi xoáy **tối đa 2 lượt cho mỗi câu chính**. **Không bao giờ được thấy rubric** (keys, traps, truth, tiêu chí Product Thinking); chỉ nhận payload công khai.
- Hai agent dùng hai kiểu state tách biệt (`AcademicPlannerEvaluatorState`, `IsolatedInterviewSessionState`). `src/schemas/public.py` (payload công khai) tách khỏi `src/schemas/sealed.py` (rubric niêm phong). `retriever.py` chỉ gắn cho Agent 1. Agent 1 nằm ở `src/agent1_evaluator/` và chạy trong dịch vụ `evaluator`; Agent 2 nằm ở `src/agent2_interviewer/` và chạy trong dịch vụ `interviewer`; luật phỏng vấn nằm ở `src/interview_flow.py`. Rubric lưu ở database PostgreSQL riêng (`sealed`) mà role của dịch vụ `interviewer` không có quyền đọc; truy cập qua cổng `SealedStore`, chỉ Agent 1 và `evaluator` được dùng.
- `eval/leakage_test.py` kiểm tra Agent 2 không nhắc tới key/bẫy của rubric. Mọi thay đổi có truyền dữ liệu sang Agent 2 phải giữ được điều này.

### Quy tắc chấm điểm (blueprint mục 5.5)

- Topic score = `clamp(tổng điểm key đúng − tổng điểm phạt bẫy, 0, 10)`.
- Dính bẫy ở lượt đầu nhưng tự sửa đúng sau khi bị hỏi vặn: chỉ trừ 0.5.
- Vẫn bảo vệ một Critical Red Flag sau khi bị hỏi vặn: chủ đề đó tối đa 5.0.
- Trọng số: Project 30%, Skills & Technical 40%, JD-gap 15%, Tình huống 15%. Phần giới thiệu không chấm kỹ thuật.
- Product Thinking báo cáo riêng, **không cộng vào điểm kỹ thuật**.
- Chấm theo ý nghĩa, chịu được lỗi STT. Lưu cả transcript thô và bản đã dọn.

### Quy tắc dừng

Không cố định số câu. Dừng khi: mọi giai đoạn đã xong, mọi yêu cầu JD đã được hỏi **và có trả lời**, và không còn chủ đề "chưa rõ". Trần cứng: 10 câu chính (`MAX_MAIN_QUESTIONS`). Mặc định không có trần thời gian; bật bằng `INTERVIEW_TIME_LIMIT_MINUTES` (5–180 phút) nếu cần.

## 5. Ràng buộc dữ liệu

- 3 file PDF ghi chú trong `data/interview_bank/` **chỉ chứa ảnh, không có lớp văn bản** (PyMuPDF trích ra rỗng). Phải OCR / LLM Vision trước (`ocr_markdown/`, kiểm bằng `scripts/ocr_ingest.py check`). Ảnh gốc từng trang nằm trong `source_notes_and_images/images*/`.
- **PDF thứ 4** `RAG-Architectures-for-AI-Engineers.pdf` (41 trang) **có lớp văn bản**, trích bằng PyMuPDF (`scripts/ocr_ingest.py extract-pdf`) ra `ocr_markdown/rag_architectures/`. PyMuPDF dùng giấy phép AGPL-3.0 (người dùng đã chấp nhận, xem `docs/deployment.md`).
- Keys và traps trong `concept_questions.json` **phải do người duyệt**, bản nháp của LLM chưa phải bản cuối. Mục tiêu MVP: 30–40 câu chất lượng cao.
- `data/reference_books/` chỉ dành cho Phase 2 (module ôn tập sau phỏng vấn), không đọc trong lúc phát triển MVP.
- **Không commit** PDF ghi chú và `reference_books/` (bản quyền). Repo công khai chỉ chứa code và dữ liệu tự tổng hợp.

## 6. Quyền riêng tư và triển khai

- Ẩn PII và thuộc tính nhạy cảm (tên trường, giới tính, tuổi, quê quán) bằng `pii_redactor.py` **trước khi** dữ liệu tới LLM, log hoặc nơi lưu trữ, trên mọi ô nhập và mọi transcript.
- File CV và audio chỉ xử lý trong bộ nhớ, không ghi ra đĩa.
- Log chỉ chứa ID phiên và số liệu kỹ thuật, không chứa nội dung JD, CV hay transcript. Không dùng công cụ tracing LLM gửi nguyên prompt ra ngoài.
- **Lộ trình (chốt 2026-11-26):** làm xong **sản phẩm hoàn chỉnh chạy local** trước (`docker compose up`: `interviewer` FastAPI, `evaluator`, frontend React, PostgreSQL), rồi mới deploy. **Cloud đã chốt: GCP `asia-east1`** (GCP chốt 2026-12-10, đổi sang Đài Loan 2026-12-13; chỉ dựng một môi trường prod, Cloud SQL `db-f1-micro`, chỉ mở cửa 8h–24h giờ Việt Nam và tắt database ngoài giờ): Firebase Hosting (`*.web.app`) + Cloud Run `interviewer`/`evaluator` scale về 0 + Cloud SQL PostgreSQL 17 Private IP + Cloud Tasks/Cloud Scheduler + GCS cho index RAG; BYOK bật mặc định trên cloud.
- Database: **PostgreSQL** cho cả local và cloud (GCP Cloud SQL, chỉ Private IP, bắt buộc TLS). Hai database tách biệt: phiên phỏng vấn (`interviewer` đọc/ghi) và `sealed` (rubric, chỉ role của `evaluator` đọc được). Lưu state phiên sau mỗi lượt; dữ liệu phiên tự xóa trong vòng **24 giờ** (job dọn mỗi giờ; trên cloud `SESSION_TTL_HOURS=16` vì ban đêm database tắt). Không dùng state chỉ trong bộ nhớ hay SQLite.
- Mọi thứ phụ thuộc hạ tầng đi qua cổng trong `src/ports/` (`SessionStore`, `SealedStore`, `TaskQueue`, `TaskNotifier`, LLM, STT, embedding): bản local dùng adapter local (`TaskNotifier` là Noop), GCP thêm adapter (`CloudTasksNotifier` gọi REST bằng `httpx`). Agent và API không import SDK của cloud.
- Chi tiết chạy local và deploy GCP ở `docs/deployment.md` (mục 10 và 13), từng bước dựng hạ tầng ở `infra/README.md`. Hạ tầng dựng bằng Terraform; `terraform apply` và `firebase deploy` do người dùng tự chạy. Trên GCP, `interviewer-sa` không được cấp secret URL của database `sealed` (cô lập rubric ở tầng IAM).

## 7. Quy trình git

- Mô hình nhánh: `main` (ổn định, phát hành bằng tag `vX.Y.Z`) ← `develop` (tích hợp) ← `feature/<tên>` cho từng chức năng, merge qua Pull Request.
- Commit theo Conventional Commits, mô tả tiếng Việt: `type(scope): mô tả`, ví dụ `feat(ocr): chép 45 trang ảnh ra markdown`, `docs(deploy): …`, `ci: …`.
- **Người dùng tự làm mọi thao tác git** (tạo nhánh, commit, push, merge, gắn tag). Công cụ AI chỉ được chạy `git status`, `git diff`, `git log`, và đưa lệnh để người dùng tự chạy.
