#!/usr/bin/env bash
# Khởi tạo role và database lúc PostgreSQL chạy lần đầu (thư mục dữ liệu còn trống).
# Mật khẩu lấy từ biến môi trường của container và truyền cho psql bằng -v, không nội suy vào SQL.
set -euo pipefail

: "${API_APP_PASSWORD:?Thiếu API_APP_PASSWORD}"
: "${WORKER_APP_PASSWORD:?Thiếu WORKER_APP_PASSWORD}"

psql -v ON_ERROR_STOP=1 \
  --username "$POSTGRES_USER" --dbname postgres \
  -v api_pw="$API_APP_PASSWORD" -v worker_pw="$WORKER_APP_PASSWORD" <<'SQL'
CREATE ROLE api_app LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE PASSWORD :'api_pw';
CREATE ROLE worker_app LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE PASSWORD :'worker_pw';

CREATE DATABASE interview;
CREATE DATABASE sealed;

REVOKE CONNECT ON DATABASE interview FROM PUBLIC;
REVOKE CONNECT ON DATABASE sealed FROM PUBLIC;

GRANT CONNECT ON DATABASE interview TO api_app, worker_app;
GRANT CONNECT ON DATABASE sealed TO worker_app;
SQL
