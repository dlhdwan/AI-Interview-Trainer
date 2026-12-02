-- Database `sealed`, migration 002: mỗi lần lập kế hoạch có một dòng rubric riêng.
-- Khóa chính đổi từ (session_id) thành (session_id, plan_id) để hai worker lập kế hoạch cùng
-- lúc cho một phiên không ghi đè rubric của nhau (xem docs/deployment.md mục 10.8).
--
-- plan_id là NOT NULL. Dòng cũ (trước migration này) lấy plan_id từ chính nội dung rubric
-- (`rubric->>'plan_id'`); dòng cũ không có plan_id nào thì nhận chuỗi rỗng '' (dữ liệu từ thời
-- chưa có plan_id; chỉ khớp với phiên cũng không có plan_id, và bị xóa theo hạn 24 giờ như cũ).
-- Dòng mới do worker ghi luôn có plan_id 32 ký tự hex.

ALTER TABLE rubrics ADD COLUMN plan_id text;
UPDATE rubrics SET plan_id = COALESCE(rubric->>'plan_id', '');
ALTER TABLE rubrics ALTER COLUMN plan_id SET NOT NULL;
ALTER TABLE rubrics ADD CONSTRAINT rubrics_plan_id_format CHECK (plan_id ~ '^([0-9a-f]{32})?$');
ALTER TABLE rubrics DROP CONSTRAINT rubrics_pkey;
ALTER TABLE rubrics ADD PRIMARY KEY (session_id, plan_id);

INSERT INTO schema_migrations (version) VALUES (2) ON CONFLICT (version) DO NOTHING;
