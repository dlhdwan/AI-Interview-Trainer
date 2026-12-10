-- Hỗ trợ BYOK (người dùng tự nhập khóa API LLM): lưu bản mã hóa AES-256-GCM theo phiên,
-- chỉ dùng trong lúc lập kế hoạch/phỏng vấn/chấm điểm và xóa về NULL ngay khi phiên kết thúc.

ALTER TABLE sessions
    ADD COLUMN IF NOT EXISTS llm_api_key_enc TEXT;
