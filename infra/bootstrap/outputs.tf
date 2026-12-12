output "state_bucket" {
  description = "Bucket state, dùng cho terraform init -backend-config=\"bucket=...\"."
  value       = google_storage_bucket.tf_state.name
}

output "artifact_registry_path" {
  description = "Tiền tố đường dẫn image: <path>/interviewer:<tag>, <path>/evaluator:<tag>."
  value       = "${google_artifact_registry_repository.images.location}-docker.pkg.dev/${var.project_id}/${google_artifact_registry_repository.images.repository_id}"
}

output "workload_identity_provider" {
  description = "Tên đầy đủ của provider WIF (không phải bí mật; lưu thành biến của repo GitHub)."
  value       = google_iam_workload_identity_pool_provider.github.name
}

output "ci_service_account_email" {
  description = "Email service account CI (không phải bí mật; lưu thành biến của repo GitHub)."
  value       = google_service_account.ci.email
}
