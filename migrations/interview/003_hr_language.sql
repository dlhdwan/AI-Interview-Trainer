-- Database `interview`, migration 003: ngôn ngữ phần HR (giai đoạn 1 và 6) chọn riêng.
-- - hr_language: 'vi' hoặc 'en'. Giai đoạn 2-5 vẫn theo technical_language.
-- Phiên cũ nhận 'en' (trước đây giai đoạn 1 luôn tiếng Anh). Quyền trên bảng `sessions` đã có từ 001.

ALTER TABLE sessions
    ADD COLUMN hr_language text NOT NULL DEFAULT 'en' CHECK (hr_language IN ('vi', 'en'));

INSERT INTO schema_migrations (version) VALUES (3) ON CONFLICT (version) DO NOTHING;
