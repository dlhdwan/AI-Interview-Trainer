## Thay đổi
- 

## Cách kiểm thử
- 

## Checklist bảo mật & chất lượng
- [ ] **Cô lập rubric:** Dữ liệu truyền sang Agent 2 và API response chỉ đi qua `schemas/public.py`; không import `schemas/sealed.py` hay `retriever` ngoài vùng Agent 1.
- [ ] **PII & log sạch:** Đầu vào và transcript đi qua `pii_redactor` (gồm thuộc tính nhạy cảm như tên trường, giới tính, tuổi, quê quán); không log nội dung JD, CV, transcript, rubric hay khóa bí mật.
- [ ] **Dữ liệu & bản quyền:** Không commit file PDF ghi chú, `data/reference_books/`, `ocr_markdown/`, `.env` hoặc state Terraform; không tự động đánh dấu `"review_status": "approved"` trong ngân hàng câu hỏi.
- [ ] **Kiểm tra tự động:** `uv run ruff check .`, `uv run ruff format --check .` và `uv run pytest -m "not integration"` đều pass.
