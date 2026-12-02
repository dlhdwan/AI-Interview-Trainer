"""Cửa nhập liệu duy nhất cho dữ liệu người dùng (JD, Project Pitch, Skills, CV, câu trả lời).

Mọi văn bản từ ứng viên phải đi qua gói này để kiểm tra, chuẩn hóa và ẩn PII bằng code cục bộ
trước khi tới LLM, log hoặc nơi lưu trữ. Gói này không import rubric niêm phong, vùng Agent 1
hay worker.
"""
