# Chỉ tạo VỎ secret. Giá trị (secret version) do người dùng tự thêm bằng gcloud để không nằm trong
# state hay repo. Quyền đọc cấp ở mức từng secret.
#
# Lệch so với yêu cầu ban đầu: thay một secret `session-database-url` bằng hai secret
# `interviewer-session-database-url` và `evaluator-session-database-url`, vì hai dịch vụ dùng hai
# role database khác nhau (interviewer_app, evaluator_app) cho cùng database `interview`; tách ra để
# interviewer không đọc được mật khẩu của evaluator_app (tối thiểu quyền).

locals {
  # Secret mà interviewer-sa không bao giờ được đọc (kiểm bằng precondition ở resource accessor).
  interviewer_forbidden_secrets = [
    "sealed-database-url",
    "evaluator-session-database-url",
    "migrate-interview-database-url",
    "migrate-sealed-database-url",
    "db-evaluator-password",
    "db-admin-password",
  ]

  # Evaluator ở APP_ENV=production vẫn bị Settings đòi RATE_LIMIT_IP_SALT khác rỗng (validator dùng
  # chung cho mọi dịch vụ) dù nó không băm IP. Chỉ khi đó mới cấp salt cho evaluator.
  evaluator_needs_salt = var.app_env == "production"

  interviewer_secrets = concat(
    [
      "interviewer-session-database-url",
      "rate-limit-ip-salt",
      "byok-encryption-key",
    ],
    var.enable_llm_api_key_secret ? ["llm-api-key"] : [],
    var.enable_stt_api_key_secret ? ["stt-api-key"] : [],
  )

  evaluator_secrets = concat(
    [
      "evaluator-session-database-url",
      "sealed-database-url",
      "byok-encryption-key",
    ],
    local.evaluator_needs_salt ? ["rate-limit-ip-salt"] : [],
    var.enable_llm_api_key_secret ? ["llm-api-key"] : [],
  )

  migrate_secrets = [
    "migrate-interview-database-url",
    "migrate-sealed-database-url",
  ]

  db_init_secrets = var.enable_db_init_job ? [
    "db-admin-password",
    "db-interviewer-password",
    "db-evaluator-password",
  ] : []

  all_secret_ids = toset(concat(
    local.interviewer_secrets,
    local.evaluator_secrets,
    local.migrate_secrets,
    local.db_init_secrets,
  ))

  service_account_emails = {
    interviewer = google_service_account.interviewer.email
    evaluator   = google_service_account.evaluator.email
    migrate     = google_service_account.migrate.email
    db_init     = var.enable_db_init_job ? google_service_account.db_init[0].email : ""
  }

  secret_access = concat(
    [for s in local.interviewer_secrets : { secret = s, account = "interviewer" }],
    [for s in local.evaluator_secrets : { secret = s, account = "evaluator" }],
    [for s in local.migrate_secrets : { secret = s, account = "migrate" }],
    [for s in local.db_init_secrets : { secret = s, account = "db_init" }],
  )
}

resource "google_secret_manager_secret" "this" {
  for_each = local.all_secret_ids

  project   = var.project_id
  secret_id = each.value
  labels    = local.labels

  # Giữ dữ liệu trong region đã chọn.
  replication {
    user_managed {
      replicas {
        location = var.region
      }
    }
  }

  depends_on = [google_project_service.apis]
}

resource "google_secret_manager_secret_iam_member" "accessor" {
  for_each = { for a in local.secret_access : "${a.account}/${a.secret}" => a }

  project   = var.project_id
  secret_id = google_secret_manager_secret.this[each.value.secret].secret_id
  role      = "roles/secretmanager.secretAccessor"
  member    = "serviceAccount:${local.service_account_emails[each.value.account]}"

  # Chốt chặn cô lập rubric ở tầng hạ tầng: interviewer tuyệt đối không được đọc secret của sealed,
  # mật khẩu của evaluator_app hay URL/mật khẩu của role chủ sở hữu. Dùng precondition (không dùng
  # khối `check`) để ai sửa danh sách ở trên làm vỡ điều này thì plan/apply dừng hẳn, không chỉ cảnh báo.
  lifecycle {
    precondition {
      condition     = length(setintersection(toset(local.interviewer_secrets), toset(local.interviewer_forbidden_secrets))) == 0
      error_message = "interviewer-sa không được đọc secret của sealed, của evaluator_app hay của role chủ sở hữu."
    }
  }
}
