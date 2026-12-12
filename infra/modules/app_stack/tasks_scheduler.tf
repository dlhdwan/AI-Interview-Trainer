# Hàng đợi Cloud Tasks: interviewer đẩy một task rỗng mỗi khi thêm job vào bảng `jobs`; Cloud Tasks
# gọi POST <evaluator>/internal/tasks/drain bằng OIDC. Bảng `jobs` vẫn là nguồn sự thật (outbox):
# mất task thì job vẫn nằm trong bảng và được vòng sweep mỗi giờ vớt lại. drain idempotent nên
# task bị gọi lặp hay thử lại đều an toàn.
resource "google_cloud_tasks_queue" "evaluator" {
  project  = var.project_id
  location = var.region
  name     = "${var.name_prefix}-evaluator-drain"

  rate_limits {
    max_dispatches_per_second = var.tasks_max_dispatches_per_second
    max_concurrent_dispatches = var.tasks_max_concurrent_dispatches
  }

  retry_config {
    max_attempts  = 5
    min_backoff   = "10s"
    max_backoff   = "300s"
    max_doublings = 4
  }

  depends_on = [google_project_service.apis]
}

# Cloud Scheduler mỗi giờ gọi POST <evaluator>/internal/sweep: dọn dữ liệu hết hạn (cơ chế duy nhất
# giữ cam kết xóa sau 24 giờ), đặt lại job treo, xử lý nốt job đến hạn.
resource "google_cloud_scheduler_job" "sweep" {
  count = var.deploy_workloads ? 1 : 0

  project          = var.project_id
  region           = var.region
  name             = "${var.name_prefix}-evaluator-sweep"
  description      = "Dọn dữ liệu hết hạn và vớt job của evaluator"
  schedule         = local.sweep_schedule
  time_zone        = var.scheduler_time_zone
  attempt_deadline = "300s"

  retry_config {
    retry_count = 1
  }

  http_target {
    http_method = "POST"
    uri         = "${local.evaluator_url}/internal/sweep"

    oidc_token {
      service_account_email = google_service_account.scheduler_invoker.email
      audience              = local.evaluator_url
    }
  }

  depends_on = [google_project_service.apis]
}
