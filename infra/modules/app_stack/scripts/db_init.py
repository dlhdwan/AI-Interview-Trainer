"""Khởi tạo role và quyền database cho Cloud SQL (chạy trong Cloud Run Job db-init).

Tương đương docker/postgres/init/01_roles_and_databases.sh của bản local, khác ở ba điểm:
- Hai database `interview` và `sealed` đã do Terraform tạo (google_sql_database); script chỉ tạo nếu
  còn thiếu.
- Idempotent: chạy lại được (role đã có thì chỉ đổi mật khẩu), không lỗi như bản local.
- Kết nối bằng role `postgres` của Cloud SQL (không phải superuser thật) nên cuối script KIỂM LẠI
  quyền thực tế; sai thì thoát mã 1 để không bao giờ để lọt tình trạng interviewer_app vào được
  database sealed.

Môi trường: DB_HOST (IP private của Cloud SQL), DB_ADMIN_PASSWORD, DB_INTERVIEWER_PASSWORD,
DB_EVALUATOR_PASSWORD (lấy từ Secret Manager). Không in mật khẩu hay URL ra log.
"""

import os
import sys

import psycopg
from psycopg import sql

APP_ROLES = {
    "interviewer_app": "DB_INTERVIEWER_PASSWORD",
    "evaluator_app": "DB_EVALUATOR_PASSWORD",
}
DATABASES = ("interview", "sealed")
# role -> danh sách database được CONNECT. interviewer_app tuyệt đối không có `sealed`.
CONNECT_GRANTS = {
    "interviewer_app": ("interview",),
    "evaluator_app": ("interview", "sealed"),
}


def require_env(name: str) -> str:
    """Đọc biến môi trường bắt buộc; thiếu thì thoát mã 1 (không in giá trị)."""
    value = os.environ.get(name, "")
    if not value:
        print(f"Thiếu biến môi trường {name}.", file=sys.stderr)
        sys.exit(1)
    return value


def upsert_role(conn: psycopg.Connection, role: str, password: str) -> None:
    """Tạo role (hoặc đổi mật khẩu nếu đã có): chỉ LOGIN, không superuser, không tạo DB/role."""
    exists = conn.execute("SELECT 1 FROM pg_roles WHERE rolname = %s", (role,)).fetchone()
    verb = "ALTER" if exists else "CREATE"
    conn.execute(
        sql.SQL("{} ROLE {} LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE PASSWORD {}").format(
            sql.SQL(verb), sql.Identifier(role), sql.Literal(password)
        )
    )
    print(f"role {role}: {'đã cập nhật' if exists else 'đã tạo'}")


def ensure_database(conn: psycopg.Connection, name: str) -> None:
    """Tạo database nếu còn thiếu; thử đặt chủ sở hữu là `postgres` để REVOKE có hiệu lực."""
    exists = conn.execute("SELECT 1 FROM pg_database WHERE datname = %s", (name,)).fetchone()
    if not exists:
        conn.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(name)))
        print(f"database {name}: đã tạo")
    try:
        conn.execute(sql.SQL("ALTER DATABASE {} OWNER TO postgres").format(sql.Identifier(name)))
    except psycopg.Error:
        # Không đổi được chủ sở hữu thì để bước kiểm tra cuối quyết định có đủ quyền hay không.
        print(f"database {name}: không đổi được chủ sở hữu (bỏ qua, sẽ kiểm tra quyền ở cuối)")


def apply_grants(conn: psycopg.Connection) -> None:
    """Thu hồi CONNECT mặc định của PUBLIC rồi cấp lại đúng role."""
    for database in DATABASES:
        conn.execute(
            sql.SQL("REVOKE CONNECT ON DATABASE {} FROM PUBLIC").format(sql.Identifier(database))
        )
    for role, databases in CONNECT_GRANTS.items():
        for database in databases:
            conn.execute(
                sql.SQL("GRANT CONNECT ON DATABASE {} TO {}").format(
                    sql.Identifier(database), sql.Identifier(role)
                )
            )


def has_connect(conn: psycopg.Connection, role: str, database: str) -> bool:
    """Quyền CONNECT thực tế của role (đã tính cả PUBLIC và thừa kế)."""
    row = conn.execute(
        "SELECT has_database_privilege(%s, %s, 'CONNECT')", (role, database)
    ).fetchone()
    return bool(row and row[0])


def verify(conn: psycopg.Connection) -> bool:
    """Kiểm tra ma trận quyền CONNECT khớp đúng thiết kế cô lập rubric."""
    ok = True
    for role, allowed in CONNECT_GRANTS.items():
        for database in DATABASES:
            actual = has_connect(conn, role, database)
            expected = database in allowed
            if actual != expected:
                ok = False
                print(f"SAI QUYỀN: {role} CONNECT {database} = {actual}, mong đợi {expected}")
    return ok


def main() -> int:
    """Điểm vào; trả mã thoát (0 là đạt)."""
    host = require_env("DB_HOST")
    admin_password = require_env("DB_ADMIN_PASSWORD")
    passwords = {role: require_env(env_name) for role, env_name in APP_ROLES.items()}

    with psycopg.connect(
        host=host,
        port=5432,
        dbname="postgres",
        user="postgres",
        password=admin_password,
        sslmode="require",
        connect_timeout=15,
        autocommit=True,
    ) as conn:
        for role, password in passwords.items():
            upsert_role(conn, role, password)
        for database in DATABASES:
            ensure_database(conn, database)
        apply_grants(conn)
        if not verify(conn):
            print("db-init thất bại: quyền CONNECT không khớp thiết kế.", file=sys.stderr)
            return 1
    print("db-init xong: quyền CONNECT đúng thiết kế (interviewer_app không vào được sealed).")
    return 0


if __name__ == "__main__":
    sys.exit(main())
