# Danh tính theo nguyên tắc tối thiểu quyền. Không service account nào có quyền owner/editor và
# không có khóa JSON. Quyền đọc secret cấp ở mức TỪNG secret (secrets.tf), không cấp ở mức project.

# --- Service account chạy dịch vụ ---
resource "google_service_account" "interviewer" {
  project      = var.project_id
  account_id   = "interviewer-sa"
  display_name = "Cloud Run interviewer (Agent 2, không đọc được rubric)"

  depends_on = [google_project_service.apis]
}

resource "google_service_account" "evaluator" {
  project      = var.project_id
  account_id   = "evaluator-sa"
  display_name = "Cloud Run evaluator (Agent 1, đọc được database sealed)"

  depends_on = [google_project_service.apis]
}

# --- Service account chỉ dùng để gắn OIDC token khi gọi evaluator ---
resource "google_service_account" "tasks_invoker" {
  project      = var.project_id
  account_id   = "tasks-invoker-sa"
  display_name = "Cloud Tasks gọi evaluator (OIDC)"

  depends_on = [google_project_service.apis]
}

resource "google_service_account" "scheduler_invoker" {
  project      = var.project_id
  account_id   = "scheduler-invoker-sa"
  display_name = "Cloud Scheduler gọi evaluator (OIDC)"

  depends_on = [google_project_service.apis]
}

# --- Service account của hai Cloud Run Job (chỉ đọc đúng secret của mình) ---
resource "google_service_account" "migrate" {
  project      = var.project_id
  account_id   = "migrate-sa"
  display_name = "Cloud Run Job migrate (role chủ sở hữu database)"

  depends_on = [google_project_service.apis]
}

resource "google_service_account" "db_init" {
  count = var.enable_db_init_job ? 1 : 0

  project      = var.project_id
  account_id   = "db-init-sa"
  display_name = "Cloud Run Job db-init (tạo role database, chạy một lần)"

  depends_on = [google_project_service.apis]
}

# interviewer được tạo task trên đúng hàng đợi (mức resource, không mức project).
resource "google_cloud_tasks_queue_iam_member" "interviewer_enqueuer" {
  project  = var.project_id
  location = var.region
  name     = google_cloud_tasks_queue.evaluator.name
  role     = "roles/cloudtasks.enqueuer"
  member   = "serviceAccount:${google_service_account.interviewer.email}"
}

# evaluator cũng tự tạo task hẹn giờ (scheduleTime) khi một job được hẹn thử lại (backoff), nên cũng
# cần quyền tạo task trên đúng hàng đợi này.
resource "google_cloud_tasks_queue_iam_member" "evaluator_enqueuer" {
  project  = var.project_id
  location = var.region
  name     = google_cloud_tasks_queue.evaluator.name
  role     = "roles/cloudtasks.enqueuer"
  member   = "serviceAccount:${google_service_account.evaluator.email}"
}

# Gắn OIDC token của tasks-invoker-sa vào task đòi quyền actAs trên service account đó.
resource "google_service_account_iam_member" "interviewer_acts_as_tasks_invoker" {
  service_account_id = google_service_account.tasks_invoker.name
  role               = "roles/iam.serviceAccountUser"
  member             = "serviceAccount:${google_service_account.interviewer.email}"
}

resource "google_service_account_iam_member" "evaluator_acts_as_tasks_invoker" {
  service_account_id = google_service_account.tasks_invoker.name
  role               = "roles/iam.serviceAccountUser"
  member             = "serviceAccount:${google_service_account.evaluator.email}"
}

# Cloud Scheduler: người chạy `terraform apply` (tạo job) cần actAs trên scheduler-invoker-sa; chủ
# project đã có sẵn quyền này nên không tạo binding thừa ở đây.

# --- Quyền gọi evaluator: CHỈ hai service account invoker, và CHỈ trên service evaluator ---
resource "google_cloud_run_v2_service_iam_member" "tasks_invoker_runs_evaluator" {
  count = var.deploy_workloads ? 1 : 0

  project  = var.project_id
  location = var.region
  name     = google_cloud_run_v2_service.evaluator[0].name
  role     = "roles/run.invoker"
  member   = "serviceAccount:${google_service_account.tasks_invoker.email}"
}

resource "google_cloud_run_v2_service_iam_member" "scheduler_invoker_runs_evaluator" {
  count = var.deploy_workloads ? 1 : 0

  project  = var.project_id
  location = var.region
  name     = google_cloud_run_v2_service.evaluator[0].name
  role     = "roles/run.invoker"
  member   = "serviceAccount:${google_service_account.scheduler_invoker.email}"
}

# interviewer phải cho truy cập ẩn danh: Firebase Hosting rewrite /api/** không mang danh tính
# Google. Đây là lỗ hổng biên mạng đã biết của giai đoạn 1 (docs/deployment.md, 13.5): chống bot
# và rate limit trong ứng dụng là lớp bảo vệ còn lại. Nếu org policy chặn allUsers
# (iam.allowedPolicyMemberDomains) thì bước này lỗi và cần đổi sang phương án load balancer.
resource "google_cloud_run_v2_service_iam_member" "interviewer_public" {
  count = var.deploy_workloads ? 1 : 0

  project  = var.project_id
  location = var.region
  name     = google_cloud_run_v2_service.interviewer[0].name
  role     = "roles/run.invoker"
  member   = "allUsers"
}

# --- Số project (cho URL xác định của evaluator và cho quyền đọc image ở project khác) ---
# Cùng project thì service agent của Cloud Run đã có quyền đọc image sẵn. Service agent chỉ tồn tại
# sau khi API run được bật; nếu apply báo "service account does not exist", đợi 1-2 phút rồi apply lại.
locals {
  cross_project_registry = var.artifact_registry_project_id != "" && var.artifact_registry_project_id != var.project_id
}

# Chỉ tra số project khi cần (pha 2, hoặc registry ở project khác): tránh gọi API
# cloudresourcemanager lúc project còn mới ở pha 1.
data "google_project" "this" {
  count = (var.deploy_workloads || local.cross_project_registry) ? 1 : 0

  project_id = var.project_id
}

resource "google_artifact_registry_repository_iam_member" "run_agent_reads_images" {
  count = local.cross_project_registry ? 1 : 0

  project    = var.artifact_registry_project_id
  location   = var.region
  repository = var.artifact_registry_repository
  role       = "roles/artifactregistry.reader"
  member     = "serviceAccount:service-${data.google_project.this[0].number}@serverless-robot-prod.iam.gserviceaccount.com"

  depends_on = [google_project_service.apis]
}

# Không cấp roles/cloudsql.client: kết nối tới Cloud SQL đi thẳng qua Private IP bằng TCP + TLS và
# mật khẩu role database, không dùng Cloud SQL connector hay Auth Proxy, nên không cần quyền IAM đó.
# Nếu sau này chuyển sang connector hoặc IAM database authentication thì thêm quyền này.
