output "interviewer_uri" {
  description = "URL của Cloud Run interviewer."
  value       = module.app_stack.interviewer_uri
}

output "evaluator_uri" {
  description = "URL nội bộ của Cloud Run evaluator."
  value       = module.app_stack.evaluator_uri
}

output "cloud_tasks_queue" {
  description = "Tên hàng đợi Cloud Tasks."
  value       = module.app_stack.cloud_tasks_queue
}

output "service_account_emails" {
  description = "Email các service account."
  value       = module.app_stack.service_account_emails
}

output "vector_db_bucket" {
  description = "Bucket index RAG và khuôn mẫu hỏi xoáy."
  value       = module.app_stack.vector_db_bucket
}

output "fastembed_cache_bucket" {
  description = "Bucket cache model embedding."
  value       = module.app_stack.fastembed_cache_bucket
}

output "sql_instance_name" {
  description = "Tên instance Cloud SQL."
  value       = module.app_stack.sql_instance_name
}

output "sql_private_ip" {
  description = "IP private của Cloud SQL."
  value       = module.app_stack.sql_private_ip
}

output "secret_ids" {
  description = "Các vỏ secret cần thêm phiên bản."
  value       = module.app_stack.secret_ids
}
