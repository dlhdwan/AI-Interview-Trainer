# Quy ước dự án – AI Interview Trainer

Tài liệu dùng chung cho mọi công cụ AI (Claude Code, Antigravity...). Thiết kế chi tiết nằm ở `AI_Interview_Trainer_Blueprint.md` (nguồn sự thật duy nhất, viết bằng tiếng Việt). Đọc file đó trước khi viết code.

## 1. Trạng thái dự án

**Chưa có code ứng dụng.** `src/`, `eval/`, `app.py`, `requirements.txt`, `Dockerfile` và các file JSON ngân hàng câu hỏi mới chỉ nằm trong kế hoạch. Cấu trúc thư mục dự kiến ở mục 6.2 và thứ tự thực hiện ở mục 7 của `AI_Interview_Trainer_Blueprint.md`.

- `docs/archive/AI_Interview_Trainer_Blueprint_v1_backup.md` là bản cũ, chỉ để tham khảo. Chỉ sửa `AI_Interview_Trainer_Blueprint.md`.

## 2. Môi trường

- Python 3.12, virtualenv tại `.venv/` (tạo bằng `uv`), hiện chưa cài package nào.
- Windows: kích hoạt bằng `.venv\Scripts\activate` (PowerShell) hoặc `source .venv/Scripts/activate` (Git Bash). Cài package bằng `uv pip install ...`.
- Các script trong `data/interview_bank/source_notes_and_images/` (tải ảnh, ghép PDF) cần `Pillow` và `reportlab`. Đây là công cụ thu thập dữ liệu dùng một lần, không thuộc ứng dụng.

## 3. Hệ thống làm gì

Trình mô phỏng phỏng vấn agentic RAG cho vị trí AI/ML intern/fresher. AI hiển thị câu hỏi dạng text, ứng viên trả lời bằng giọng nói (STT). Đầu vào bắt buộc: JD và Project Pitch; tùy chọn: Skills và CV.

## 4. Kiến trúc 2 agent (nguyên tắc bất biến: cô lập ngữ cảnh)

- **Agent 1 – Planner, Rubric & Evaluator:** chạy trước và sau buổi phỏng vấn. Đọc JD và Project Pitch, tra RAG trên `interview_bank`, tạo `jd_requirements`, `stage_plan` (mục tiêu từng giai đoạn + câu seed), `probe_hints` và **rubric niêm phong theo chủ đề** (`core_technical_truth`, `common_misconceptions_traps`, `must_have_keys`, điểm các key của mỗi chủ đề chuẩn hóa về 10). Sau buổi phỏng vấn, nhận transcript, gán từng cặp hỏi–đáp (kể cả câu hỏi vặn) vào chủ đề rubric và **chấm từng chủ đề riêng**.
- **Agent 2 – Isolated Interviewer:** chạy phỏng vấn trực tiếp qua 6 giai đoạn: Intro + Project (luôn bằng tiếng Anh), Đào sâu Project, Skills, Technical, Kiểm tra độ phủ JD, Tình huống. Hỏi xoáy **tối đa 2 lượt cho mỗi câu chính**. **Không bao giờ được thấy rubric** (keys, traps, truth, tiêu chí Product Thinking); chỉ nhận payload công khai.
- Hai agent dùng hai kiểu state tách biệt (`AcademicPlannerEvaluatorState`, `IsolatedInterviewSessionState`). `schemas.py` phải tách payload công khai khỏi rubric niêm phong. `retriever.py` chỉ gắn cho Agent 1.
- `eval/leakage_test.py` kiểm tra Agent 2 không nhắc tới key/bẫy của rubric. Mọi thay đổi có truyền dữ liệu sang Agent 2 phải giữ được điều này.

### Quy tắc chấm điểm (blueprint mục 5.5)

- Topic score = `clamp(tổng điểm key đúng − tổng điểm phạt bẫy, 0, 10)`.
- Dính bẫy ở lượt đầu nhưng tự sửa đúng sau khi bị hỏi vặn: chỉ trừ 0.5.
- Vẫn bảo vệ một Critical Red Flag sau khi bị hỏi vặn: chủ đề đó tối đa 5.0.
- Trọng số: Project 30%, Skills & Technical 40%, JD-gap 15%, Tình huống 15%. Phần giới thiệu không chấm kỹ thuật.
- Product Thinking báo cáo riêng, **không cộng vào điểm kỹ thuật**.
- Chấm theo ý nghĩa, chịu được lỗi STT. Lưu cả transcript thô và bản đã dọn.

### Quy tắc dừng

Không cố định số câu. Dừng khi: mọi giai đoạn đã xong, mọi yêu cầu JD đã được hỏi **và có trả lời**, và không còn chủ đề "chưa rõ". Trần cứng: khoảng 30 phút hoặc 8–10 câu chính.

## 5. Ràng buộc dữ liệu

- 3 file PDF trong `data/interview_bank/` **chỉ chứa ảnh, không có lớp văn bản** (PyMuPDF trích ra rỗng). Phải OCR / LLM Vision trước (`ocr_ingest.py` → `ocr_markdown/`). Ảnh gốc từng trang nằm trong `source_notes_and_images/images*/`.
- Keys và traps trong `concept_questions.json` **phải do người duyệt**, bản nháp của LLM chưa phải bản cuối. Mục tiêu MVP: 30–40 câu chất lượng cao.
- `data/reference_books/` chỉ dành cho Phase 2 (module ôn tập sau phỏng vấn), không đọc trong lúc phát triển MVP.
- **Không commit** PDF ghi chú và `reference_books/` (bản quyền). Repo công khai chỉ chứa code và dữ liệu tự tổng hợp.

## 6. Quyền riêng tư và triển khai

- Ẩn PII bằng `pii_redactor.py` **trước khi** dữ liệu tới LLM, log hoặc nơi lưu trữ.
- File CV và audio chỉ xử lý trong bộ nhớ, không ghi ra đĩa.
- Log chỉ chứa ID phiên và số liệu kỹ thuật, không chứa nội dung JD, CV hay transcript.
- Triển khai trên Cloud Run (stateless): lưu state phiên (rubric niêm phong, transcript) vào **Firestore** sau mỗi lượt, kèm **TTL 24 giờ**. Không dùng state chỉ trong bộ nhớ hay SQLite cục bộ.
- MVP chạy với `max-instances=1`.
