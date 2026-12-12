# Giờ mở cửa: ngoài giờ thì tắt Cloud SQL để không trả tiền máy (đĩa vẫn tính). Cloud Run đã tự về 0
# khi không có request nên không cần hẹn giờ.
#
# Ví dụ mở 8h đến 24h: 07:45 bật database, 24:00 ứng dụng ngừng phục vụ và chạy sweep lần cuối,
# 00:15 tắt database. interviewer tự biết giờ đóng cửa (SERVICE_OPEN_HOUR, SERVICE_CLOSE_HOUR) nên
# vẫn trả lời được "ngoài giờ mở cửa" khi database đang tắt.
locals {
  has_service_hours = var.service_open_hour != null && var.service_close_hour != null

  open_hour  = local.has_service_hours ? var.service_open_hour : 0
  close_hour = local.has_service_hours ? var.service_close_hour : 24

  # Lúc database tắt thì không xóa được dữ liệu. Cam kết "xóa trong vòng 24 giờ" vì vậy đòi thời
  # hạn phiên ngắn lại đúng bằng số giờ đóng cửa: hạn phiên + giờ đóng cửa = 24.
  session_ttl_hours = local.close_hour - local.open_hour

  sweep_schedule = (
    local.has_service_hours
    ? "0 ${local.close_hour % 24},${local.open_hour}-${local.close_hour - 1} * * *"
    : var.scheduler_schedule
  )

  sql_power_jobs = var.deploy_workloads && local.has_service_hours ? {
    start = {
      schedule = "45 ${(local.open_hour + 23) % 24} * * *"
      policy   = "ALWAYS"
    }
    stop = {
      schedule = "15 ${local.close_hour % 24} * * *"
      policy   = "NEVER"
    }
  } : {}
}

resource "google_service_account" "sql_scheduler" {
  count = local.has_service_hours ? 1 : 0

  project      = var.project_id
  account_id   = "sql-scheduler-sa"
  display_name = "Cloud Scheduler bật/tắt Cloud SQL theo giờ mở cửa"

  depends_on = [google_project_service.apis]
}

# Chỉ hai quyền cần để đổi trạng thái bật/tắt. Vai trò có sẵn (cloudsql.editor) rộng hơn nhiều.
resource "google_project_iam_custom_role" "sql_power" {
  count = local.has_service_hours ? 1 : 0

  project     = var.project_id
  role_id     = "interviewSqlPower"
  title       = "Bật/tắt Cloud SQL"
  description = "Đổi activationPolicy của Cloud SQL theo giờ mở cửa."
  permissions = ["cloudsql.instances.get", "cloudsql.instances.update"]
}

resource "google_project_iam_member" "sql_scheduler_power" {
  count = local.has_service_hours ? 1 : 0

  project = var.project_id
  role    = google_project_iam_custom_role.sql_power[0].name
  member  = "serviceAccount:${google_service_account.sql_scheduler[0].email}"
}

resource "google_cloud_scheduler_job" "sql_power" {
  for_each = local.sql_power_jobs

  project          = var.project_id
  region           = var.region
  name             = "${var.name_prefix}-sql-${each.key}"
  description      = "Đổi activationPolicy của Cloud SQL thành ${each.value.policy}"
  schedule         = each.value.schedule
  time_zone        = var.scheduler_time_zone
  attempt_deadline = "60s"

  # Cloud SQL từ chối (409) khi đang chạy thao tác khác: thử lại vài lần, cách nhau tăng dần.
  retry_config {
    retry_count          = 5
    min_backoff_duration = "30s"
    max_backoff_duration = "120s"
  }

  http_target {
    http_method = "PATCH"
    uri         = "https://sqladmin.googleapis.com/v1/projects/${var.project_id}/instances/${google_sql_database_instance.main.name}"
    headers     = { "Content-Type" = "application/json" }
    body        = base64encode(jsonencode({ settings = { activationPolicy = each.value.policy } }))

    oauth_token {
      service_account_email = google_service_account.sql_scheduler[0].email
      scope                 = "https://www.googleapis.com/auth/cloud-platform"
    }
  }

  lifecycle {
    precondition {
      condition     = local.open_hour >= 0 && local.open_hour < local.close_hour && local.close_hour <= 24
      error_message = "Giờ mở cửa không hợp lệ: cần 0 <= service_open_hour < service_close_hour <= 24."
    }
  }

  depends_on = [google_project_service.apis, google_project_iam_member.sql_scheduler_power]
}
