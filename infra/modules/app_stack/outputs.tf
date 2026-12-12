output "interviewer_uri" {
  description = "URL của Cloud Run interviewer (chỉ có khi deploy_workloads = true)."
  value       = var.deploy_workloads ? google_cloud_run_v2_service.interviewer[0].uri : null
}

output "evaluator_uri" {
  description = "URL nội bộ của Cloud Run evaluator (chỉ có khi deploy_workloads = true)."
  value       = var.deploy_workloads ? google_cloud_run_v2_service.evaluator[0].uri : null
}

output "cloud_tasks_queue" {
  description = "Tên hàng đợi Cloud Tasks (CLOUD_TASKS_QUEUE)."
  value       = google_cloud_tasks_queue.evaluator.name
}

output "service_account_emails" {
  description = "Email các service account."
  value = {
    interviewer       = google_service_account.interviewer.email
    evaluator         = google_service_account.evaluator.email
    tasks_invoker     = google_service_account.tasks_invoker.email
    scheduler_invoker = google_service_account.scheduler_invoker.email
    migrate           = google_service_account.migrate.email
    db_init           = var.enable_db_init_job ? google_service_account.db_init[0].email : null
  }
}

output "vector_db_bucket" {
  description = "Bucket chứa index RAG và project_probing_patterns.json (mount chỉ đọc vào evaluator)."
  value       = google_storage_bucket.vector_db.name
}

output "fastembed_cache_bucket" {
  description = "Bucket cache model embedding (mount đọc-ghi vào evaluator)."
  value       = google_storage_bucket.fastembed_cache.name
}

output "sql_instance_name" {
  description = "Tên instance Cloud SQL (dùng cho gcloud sql users set-password)."
  value       = google_sql_database_instance.main.name
}

output "sql_private_ip" {
  description = "IP private của Cloud SQL, dùng để ghép các URL database trong secret."
  value       = google_sql_database_instance.main.private_ip_address
}

output "secret_ids" {
  description = "Danh sách vỏ secret cần thêm phiên bản."
  value       = sort(tolist(local.all_secret_ids))
}

output "firebase_rewrite_service" {
  description = "Tên service Cloud Run mà firebase.json phải rewrite /api/** tới."
  value       = "interviewer"
}
