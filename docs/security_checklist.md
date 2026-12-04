# Checklist bảo mật khi review

Dùng cho mọi lần review trước khi merge vào `develop` hoặc `main`. Ngoài các lỗ hổng thông thường (injection, bypass xác thực, lộ khóa), dự án này có những rủi ro riêng dưới đây.

## 1. Rò rubric (mức cao nhất)

Agent 1 giữ rubric niêm phong. Agent 2 phỏng vấn ứng viên và không bao giờ được thấy rubric.

- Các trường rubric niêm phong: `core_technical_truth`, `common_misconceptions_traps`, `must_have_keys`, `red_flags`, tiêu chí Product Thinking.
- Chỉ được nằm trong: code của Agent 1 (`agent1_evaluator/`), dịch vụ `evaluator`, adapter của database `sealed`, model rubric niêm phong trong `schemas/sealed.py`. `interview_flow.py` và mọi thứ trong dịch vụ `interviewer` **không** được import rubric.
- **Lỗi** nếu bất kỳ trường nào ở trên có đường đi tới:
  - prompt hoặc payload của Agent 2;
  - JSON response của API (ứng viên mở DevTools là đọc được đáp án);
  - log, thông báo lỗi trả về client, hoặc code frontend.
- `retriever` chỉ gắn cho Agent 1. Agent 2 import hoặc gọi `retriever` là lỗi.
- Endpoint FastAPI phải khai `response_model` bằng model payload công khai. Trả về `dict` tự do hoặc object chứa rubric là lỗi.

## 2. PII và log

- Nội dung JD, CV, transcript, audio không được xuất hiện trong log, exception message hay file trên đĩa. Log chỉ chứa ID phiên và số liệu kỹ thuật.
- Dữ liệu phải đi qua `pii_redactor` trước khi tới LLM, log hoặc database (PostgreSQL). Ngoài PII (tên, email, số điện thoại, địa chỉ, link, ngày sinh), phải ẩn cả **thuộc tính nhạy cảm**: tên trường, giới tính, tuổi, quê quán. Áp dụng cho JD, mọi định dạng CV (PDF, DOCX, TEX) **và mọi transcript**, không chỉ CV.
- Góp ý CSAT cũng phải qua `pii_redactor`, và bản ghi `feedback/` không được chứa `session_id`.
- File upload (CV, audio) xử lý trong bộ nhớ. Ghi ra file tạm, kể cả qua cơ chế spool của `UploadFile` (file trên 1 MB), là lỗi.

## 3. Phiên

- Session ID phải ngẫu nhiên đủ mạnh (`secrets` hoặc `uuid4`) và được kiểm tra khi dùng. ID đoán được sẽ cho phép đọc rubric niêm phong của phiên khác.

## 4. Bí mật và chi phí

- Khóa API đọc qua `src/core/config.py` (`pydantic-settings`, `SecretStr`). Không hard-code, không in ra log hay response.
- Endpoint gọi LLM/STT phải có giới hạn theo phiên hoặc IP, nếu không người lạ có thể gọi liên tục để đốt chi phí.

## 5. Dữ liệu

- Không mục nào trong ngân hàng câu hỏi bị đặt `"review_status": "reviewed"` bởi code hoặc agent. Chỉ người duyệt làm việc đó (kèm `reviewed_by`, `reviewed_at`).
- Không commit PDF ghi chú, `data/reference_books/`, `ocr_markdown/`, `.env`, state Terraform.

## 6. Liêm chính nội dung sinh ra

- Bản viết lại câu trả lời theo STAR chỉ được sắp xếp lại những gì ứng viên đã nói. Phải có code kiểm tra mọi con số và tên riêng trong bản viết lại có trong câu trả lời gốc; chỗ thiếu để trống dạng `[bổ sung số liệu của bạn]`.
- Mọi phán quyết của judge phải kèm câu trích được code kiểm chứng; không có bằng chứng thì không tính key, không phạt bẫy.
- Nhu cầu tách từ JD/CV phải có câu trích nằm trong đầu vào; không có thì loại.
