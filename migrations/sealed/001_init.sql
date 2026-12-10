-- Database `sealed`: nơi duy nhất lưu rubric niêm phong của từng phiên.
-- Chạy bằng role chủ sở hữu (docker/postgres/init/02_migrate.sh hoặc `scripts.migrate`).
-- Chỉ role evaluator_app được cấp quyền. Không role nào khác được cấp quyền ở đây.

CREATE TABLE schema_migrations (
    version    integer PRIMARY KEY,
    applied_at timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE rubrics (
    session_id     text PRIMARY KEY CHECK (session_id ~ '^[A-Za-z0-9_-]{1,64}$'),
    rubric         jsonb NOT NULL,
    schema_version integer NOT NULL DEFAULT 1,
    created_at     timestamptz NOT NULL DEFAULT now(),
    expires_at     timestamptz NOT NULL
);
CREATE INDEX rubrics_expires_at_idx ON rubrics (expires_at);

REVOKE ALL ON SCHEMA public FROM PUBLIC;
GRANT USAGE ON SCHEMA public TO evaluator_app;
GRANT SELECT, INSERT, UPDATE, DELETE ON rubrics TO evaluator_app;
GRANT SELECT ON schema_migrations TO evaluator_app;

INSERT INTO schema_migrations (version) VALUES (1) ON CONFLICT (version) DO NOTHING;
