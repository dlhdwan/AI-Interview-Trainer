-- Database `interview`: bảng phiên, lượt, báo cáo, hàng đợi, phản hồi, giới hạn tốc độ, cấu hình.
-- Chạy bằng role chủ sở hữu (docker/postgres/init/02_migrate.sh hoặc `scripts.migrate`).
-- Role interviewer_app và evaluator_app đã được tạo ở 01_roles_and_databases.sh.
-- Dữ liệu người dùng ở đây luôn đã ẩn PII trước khi ghi. Không có rubric ở database này.

CREATE TABLE schema_migrations (
    version    integer PRIMARY KEY,
    applied_at timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE sessions (
    session_id         text PRIMARY KEY CHECK (session_id ~ '^[A-Za-z0-9_-]{1,64}$'),
    status             text NOT NULL
        CHECK (status IN ('planning', 'ready', 'interviewing', 'scoring', 'done', 'failed')),
    token_hash         text NOT NULL CHECK (token_hash ~ '^[0-9a-f]{64}$'),
    technical_language text NOT NULL CHECK (technical_language IN ('vi', 'en')),
    consent_at         timestamptz NOT NULL,
    candidate_input    jsonb NOT NULL,
    plan               jsonb,
    state              jsonb,
    failure_code       text CHECK (failure_code ~ '^[a-z_]{1,64}$'),
    feedback_submitted boolean NOT NULL DEFAULT false,
    version            integer NOT NULL DEFAULT 0 CHECK (version >= 0),
    created_at         timestamptz NOT NULL,
    last_activity_at   timestamptz NOT NULL,
    expires_at         timestamptz NOT NULL
);
CREATE INDEX sessions_status_activity_idx ON sessions (status, last_activity_at);
CREATE INDEX sessions_expires_at_idx ON sessions (expires_at);

CREATE TABLE turns (
    session_id text NOT NULL REFERENCES sessions (session_id) ON DELETE CASCADE,
    turn_id    text NOT NULL,
    seq        integer NOT NULL CHECK (seq >= 0),
    stage      text NOT NULL,
    kind       text NOT NULL CHECK (kind IN ('main', 'probe')),
    data       jsonb NOT NULL,
    expires_at timestamptz NOT NULL,
    PRIMARY KEY (session_id, turn_id)
);
CREATE INDEX turns_session_seq_idx ON turns (session_id, seq);
CREATE INDEX turns_expires_at_idx ON turns (expires_at);

CREATE TABLE reports (
    session_id text PRIMARY KEY REFERENCES sessions (session_id) ON DELETE CASCADE,
    report     jsonb NOT NULL,
    created_at timestamptz NOT NULL,
    expires_at timestamptz NOT NULL
);
CREATE INDEX reports_expires_at_idx ON reports (expires_at);

-- Hàng đợi job: không chứa nội dung, chỉ loại việc và ID phiên.
-- Không có khóa ngoại tới sessions vì job purge phải sống lâu hơn phiên đã xóa.
CREATE TABLE jobs (
    id              uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    kind            text NOT NULL CHECK (kind IN ('plan', 'score', 'purge')),
    session_id      text NOT NULL,
    dedupe_key      text NOT NULL UNIQUE,
    status          text NOT NULL DEFAULT 'queued'
        CHECK (status IN ('queued', 'running', 'done', 'failed')),
    attempts        integer NOT NULL DEFAULT 0,
    max_attempts    integer NOT NULL CHECK (max_attempts >= 1),
    run_after       timestamptz NOT NULL,
    locked_at       timestamptz,
    locked_by       text,
    last_error_code text,
    created_at      timestamptz NOT NULL DEFAULT now(),
    expires_at      timestamptz NOT NULL
);
CREATE INDEX jobs_status_run_after_idx ON jobs (status, run_after);
CREATE INDEX jobs_expires_at_idx ON jobs (expires_at);

-- Phản hồi CSAT ẩn danh: cố ý không có session_id.
CREATE TABLE feedback (
    id         uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    rating     smallint NOT NULL CHECK (rating BETWEEN 1 AND 5),
    comment    text,
    versions   jsonb NOT NULL,
    created_at timestamptz NOT NULL,
    expires_at timestamptz NOT NULL
);
CREATE INDEX feedback_expires_at_idx ON feedback (expires_at);

CREATE TABLE rate_limits (
    bucket     text PRIMARY KEY,
    count      integer NOT NULL,
    expires_at timestamptz NOT NULL
);
CREATE INDEX rate_limits_expires_at_idx ON rate_limits (expires_at);

-- Đúng một dòng cấu hình vận hành, chỉ role chủ sở hữu được sửa.
CREATE TABLE runtime_config (
    id                   smallint PRIMARY KEY CHECK (id = 1),
    accept_new_sessions  boolean NOT NULL DEFAULT true,
    max_active_sessions  integer NOT NULL DEFAULT 20 CHECK (max_active_sessions >= 0),
    llm_fallback_enabled boolean NOT NULL DEFAULT false
);
INSERT INTO runtime_config (id, accept_new_sessions, max_active_sessions, llm_fallback_enabled)
VALUES (1, true, 20, false);

REVOKE ALL ON SCHEMA public FROM PUBLIC;
GRANT USAGE ON SCHEMA public TO interviewer_app, evaluator_app;
GRANT SELECT, INSERT, UPDATE, DELETE ON sessions, turns, reports, feedback, rate_limits TO interviewer_app, evaluator_app;
GRANT SELECT ON runtime_config TO interviewer_app, evaluator_app;
GRANT SELECT, INSERT ON jobs TO interviewer_app;
GRANT SELECT, INSERT, UPDATE, DELETE ON jobs TO evaluator_app;
GRANT SELECT ON schema_migrations TO evaluator_app;

INSERT INTO schema_migrations (version) VALUES (1) ON CONFLICT (version) DO NOTHING;
