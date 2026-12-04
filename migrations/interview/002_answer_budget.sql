-- Database `interview`, migration 002: trần chi phí theo phiên cho POST /answers.
-- - answer_attempts: số lần gọi POST /answers đã qua xác thực (tăng TRƯỚC khi gọi STT/LLM).
-- - stt_seconds_used: tổng số giây audio đã gửi cho nhà cung cấp STT.
-- Hai cột này không đổi `version` (đếm bằng câu UPDATE riêng, không đụng khóa lạc quan).
-- Phiên cũ nhận giá trị 0. Quyền của interviewer_app/evaluator_app trên bảng `sessions` đã có từ 001.

ALTER TABLE sessions
    ADD COLUMN answer_attempts integer NOT NULL DEFAULT 0 CHECK (answer_attempts >= 0),
    ADD COLUMN stt_seconds_used double precision NOT NULL DEFAULT 0 CHECK (stt_seconds_used >= 0);

INSERT INTO schema_migrations (version) VALUES (2) ON CONFLICT (version) DO NOTHING;
