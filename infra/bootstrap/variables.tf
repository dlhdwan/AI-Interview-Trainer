variable "project_id" {
  description = "GCP project chạy bootstrap (project 'ops', hoặc dùng luôn project prod)."
  type        = string
}

variable "region" {
  description = "Region của Artifact Registry và bucket state."
  type        = string
  default     = "asia-east1"
}

variable "state_bucket_name" {
  description = "Tên bucket lưu state Terraform (duy nhất toàn cầu)."
  type        = string
}

variable "artifact_repository_id" {
  description = "Tên repo Artifact Registry (chứa hai image interviewer và evaluator)."
  type        = string
  default     = "interview-trainer"
}

variable "github_repository" {
  description = "Repo GitHub được phép đăng nhập qua Workload Identity Federation, dạng <chủ>/<repo>."
  type        = string

  validation {
    condition     = can(regex("^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$", var.github_repository))
    error_message = "github_repository phải có dạng <chủ>/<repo>."
  }
}

variable "ci_service_account_id" {
  description = "Account ID của service account CI."
  type        = string
  default     = "github-ci-sa"
}

variable "wif_pool_id" {
  description = "ID của Workload Identity Pool."
  type        = string
  default     = "github-actions"
}

variable "wif_provider_id" {
  description = "ID của provider OIDC trong pool."
  type        = string
  default     = "github"
}

variable "state_versions_to_keep" {
  description = "Số phiên bản state cũ giữ lại trên bucket."
  type        = number
  default     = 20
}
