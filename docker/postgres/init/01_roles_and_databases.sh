#!/usr/bin/env bash
# Khởi tạo role và database lúc PostgreSQL chạy lần đầu (thư mục dữ liệu còn trống).
# Mật khẩu lấy từ biến môi trường của container và truyền cho psql bằng -v, không nội suy vào SQL.
set -euo pipefail

: "${DB_INTERVIEWER_PASSWORD:?Thiếu DB_INTERVIEWER_PASSWORD}"
: "${DB_EVALUATOR_PASSWORD:?Thiếu DB_EVALUATOR_PASSWORD}"

psql -v ON_ERROR_STOP=1 \
  --username "$POSTGRES_USER" --dbname postgres \
  -v api_pw="$DB_INTERVIEWER_PASSWORD" -v worker_pw="$DB_EVALUATOR_PASSWORD" <<'SQL'
CREATE ROLE interviewer_app LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE PASSWORD :'api_pw';
CREATE ROLE evaluator_app LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE PASSWORD :'worker_pw';

CREATE DATABASE interview;
CREATE DATABASE sealed;

REVOKE CONNECT ON DATABASE interview FROM PUBLIC;
REVOKE CONNECT ON DATABASE sealed FROM PUBLIC;

GRANT CONNECT ON DATABASE interview TO interviewer_app, evaluator_app;
GRANT CONNECT ON DATABASE sealed TO evaluator_app;
SQL
