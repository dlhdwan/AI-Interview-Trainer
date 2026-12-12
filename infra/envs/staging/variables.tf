variable "project_id" {
  description = "ID GCP project của môi trường staging."
  type        = string
}

variable "region" {
  description = "Region triển khai."
  type        = string
  default     = "asia-east1"
}

variable "deploy_workloads" {
  description = "false ở lần apply đầu (chưa có secret version); true sau khi đã thêm secret version. Xem infra/README.md."
  type        = bool
  default     = false
}

variable "enable_db_init_job" {
  description = "Bật job db-init (tạo role database). Đặt lại false sau khi chạy xong."
  type        = bool
  default     = false
}

variable "interviewer_image" {
  description = "Image interviewer trong Artifact Registry (nên ghim digest)."
  type        = string
}

variable "evaluator_image" {
  description = "Image evaluator trong Artifact Registry (nên ghim digest)."
  type        = string
}

variable "artifact_registry_project_id" {
  description = "Project chứa Artifact Registry nếu khác project này; để trống nếu cùng project."
  type        = string
  default     = ""
}

variable "artifact_registry_repository" {
  description = "Tên repo Artifact Registry."
  type        = string
  default     = "interview-trainer"
}

variable "agent1_model" {
  description = "Tên model Gemini cho Agent 1."
  type        = string
}

variable "agent2_model" {
  description = "Tên model Gemini cho Agent 2."
  type        = string
}

variable "extractor_model" {
  description = "Tên model Gemini cho tách nhu cầu và trích CV."
  type        = string
}

variable "enable_llm_api_key_secret" {
  description = "Tạo vỏ secret llm-api-key (khóa Gemini của server). Để false nếu chỉ dùng BYOK."
  type        = bool
  default     = false
}

variable "enable_stt_api_key_secret" {
  description = "Tạo vỏ secret stt-api-key (khóa Groq của server). Để false nếu chỉ dùng BYOK."
  type        = bool
  default     = false
}

variable "allowed_origins" {
  description = "ALLOWED_ORIGINS của interviewer; để trống thì dùng https://<project_id>.web.app."
  type        = list(string)
  default     = []
}

variable "trusted_proxy_hops" {
  description = "TRUSTED_PROXY_HOPS; 2 là ước đoán, phải đo thực tế (infra/README.md)."
  type        = number
  default     = 2
}

# --- Khác biệt giữa staging và prod (mặc định của staging) ---
variable "sql_tier" {
  description = "Cấu hình máy Cloud SQL."
  type        = string
  default     = "db-f1-micro"
}

variable "sql_deletion_protection" {
  description = "Chặn xóa Cloud SQL."
  type        = bool
  default     = false
}

variable "run_deletion_protection" {
  description = "Chặn xóa Cloud Run service và job bằng Terraform."
  type        = bool
  default     = false
}

variable "interviewer_max_instances" {
  description = "Số bản sao tối đa của interviewer."
  type        = number
  default     = 2
}

variable "evaluator_max_instances" {
  description = "Số bản sao tối đa của evaluator."
  type        = number
  default     = 1
}

variable "service_open_hour" {
  description = "Giờ mở cửa (giờ Việt Nam). Đặt null cùng service_close_hour để mở cả ngày."
  type        = number
  default     = 8
}

variable "service_close_hour" {
  description = "Giờ đóng cửa (giờ Việt Nam, 24 là nửa đêm). Ngoài giờ thì Cloud SQL tắt để tiết kiệm."
  type        = number
  default     = 24
}

variable "buckets_force_destroy" {
  description = "Cho phép xóa bucket còn object khi destroy."
  type        = bool
  default     = true
}
