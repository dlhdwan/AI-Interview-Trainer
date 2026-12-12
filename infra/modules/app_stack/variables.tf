# ------------------------------------------------------------------------------------------
# Định danh môi trường
# ------------------------------------------------------------------------------------------
variable "project_id" {
  description = "ID GCP project của môi trường này (mỗi môi trường một project; tên secret và service account cố định nên không dùng chung project)."
  type        = string
}

variable "region" {
  description = "Region triển khai. Chốt asia-east1 (Đài Loan): rẻ hơn Singapore và cùng chỗ với Firebase Hosting. Đổi region thì sửa cả firebase.json."
  type        = string
  default     = "asia-east1"
}

variable "environment" {
  description = "Tên môi trường, chỉ dùng để gắn nhãn: staging hoặc prod."
  type        = string

  validation {
    condition     = contains(["staging", "prod"], var.environment)
    error_message = "environment phải là staging hoặc prod."
  }
}

variable "app_env" {
  description = "Giá trị APP_ENV của ứng dụng. production bật các kiểm tra cứng của Settings (cookie Secure, muối IP, ALLOWED_ORIGINS, cấm provider fake)."
  type        = string
  default     = "production"

  validation {
    condition     = contains(["staging", "production"], var.app_env)
    error_message = "app_env phải là staging hoặc production."
  }
}

variable "name_prefix" {
  description = "Tiền tố tên cho VPC, Cloud SQL, bucket và hàng đợi."
  type        = string
  default     = "interview"
}

# ------------------------------------------------------------------------------------------
# Cổng "triển khai workload": tách hai pha apply (xem infra/README.md)
# ------------------------------------------------------------------------------------------
variable "deploy_workloads" {
  description = "false: chỉ dựng hạ tầng nền (mạng, Cloud SQL, IAM, vỏ secret, bucket, hàng đợi). true: tạo thêm Cloud Run service/job và Cloud Scheduler. Cloud Run đòi secret đã có phiên bản, nên đặt true SAU khi đã thêm secret version."
  type        = bool
  default     = false
}

variable "enable_db_init_job" {
  description = "Tạo Cloud Run Job db-init (tạo role và phân quyền database) cùng 3 vỏ secret mật khẩu. Chỉ có tác dụng khi deploy_workloads = true. Chạy xong nên đặt lại false."
  type        = bool
  default     = false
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

# ------------------------------------------------------------------------------------------
# Image
# ------------------------------------------------------------------------------------------
variable "interviewer_image" {
  description = "Đường dẫn đầy đủ image interviewer trong Artifact Registry, nên ghim theo digest (…/interviewer@sha256:…). Cũng dùng cho job migrate và db-init."
  type        = string
}

variable "evaluator_image" {
  description = "Đường dẫn đầy đủ image evaluator trong Artifact Registry, nên ghim theo digest."
  type        = string
}

variable "artifact_registry_project_id" {
  description = "Project chứa Artifact Registry nếu khác project này (để cấp quyền đọc cho service agent của Cloud Run). Để trống nếu registry nằm cùng project."
  type        = string
  default     = ""
}

variable "artifact_registry_repository" {
  description = "Tên repo Artifact Registry (chỉ dùng khi artifact_registry_project_id khác project này)."
  type        = string
  default     = "interview-trainer"
}

# ------------------------------------------------------------------------------------------
# Mạng
# ------------------------------------------------------------------------------------------
variable "subnet_cidr" {
  description = "Dải IP của subnet cho Direct VPC Egress (mỗi instance Cloud Run lấy một IP; tối thiểu /26)."
  type        = string
  default     = "10.10.0.0/24"
}

variable "psa_prefix_length" {
  description = "Độ dài prefix của dải Private Service Access dành cho Cloud SQL."
  type        = number
  default     = 20
}

# ------------------------------------------------------------------------------------------
# Cloud SQL
# ------------------------------------------------------------------------------------------
variable "sql_tier" {
  description = "Cấu hình máy Cloud SQL (ví dụ db-f1-micro, db-g1-small, db-custom-1-3840). db-f1-micro chỉ nhận 25 kết nối, xem db_pool_max_size."
  type        = string
  default     = "db-f1-micro"
}

variable "sql_disk_size_gb" {
  description = "Dung lượng đĩa ban đầu (GB). Dữ liệu phiên tự xóa sau 24 giờ nên rất nhỏ."
  type        = number
  default     = 10
}

variable "db_pool_max_size" {
  description = "DB_POOL_MAX_SIZE: số kết nối tối đa của mỗi pool. interviewer có 1 pool, evaluator có 2 (interview và sealed), nên tổng = interviewer_max_instances x pool + evaluator_max_instances x 2 x pool. Tổng phải dưới max_connections của máy (db-f1-micro 25, db-g1-small 50), chừa chỗ cho job migrate và kết nối nội bộ của Cloud SQL."
  type        = number
  default     = 5

  validation {
    condition     = var.db_pool_max_size >= 1 && var.db_pool_max_size <= 50
    error_message = "db_pool_max_size phải nằm trong 1..50 (giới hạn của Settings)."
  }
}

variable "sql_availability_type" {
  description = "ZONAL (một zone, rẻ) hoặc REGIONAL (HA, gấp đôi chi phí)."
  type        = string
  default     = "ZONAL"

  validation {
    condition     = contains(["ZONAL", "REGIONAL"], var.sql_availability_type)
    error_message = "sql_availability_type phải là ZONAL hoặc REGIONAL."
  }
}

variable "sql_deletion_protection" {
  description = "Chặn xóa instance Cloud SQL (cả phía Terraform lẫn phía GCP). Prod bắt buộc true."
  type        = bool
  default     = true
}

# ------------------------------------------------------------------------------------------
# Cloud Run
# ------------------------------------------------------------------------------------------
variable "run_deletion_protection" {
  description = "Chặn xóa Cloud Run service bằng Terraform. Prod nên true; staging để false cho dễ dọn."
  type        = bool
  default     = true
}

variable "interviewer_cpu" {
  description = "CPU của interviewer."
  type        = string
  default     = "1"
}

variable "interviewer_memory" {
  description = "RAM của interviewer. 1Gi theo quyết định; nếu Presidio/spaCy bị OOM thì nâng 2Gi."
  type        = string
  default     = "1Gi"
}

variable "interviewer_max_instances" {
  description = "Số bản sao tối đa của interviewer (trần chi phí)."
  type        = number
  default     = 2
}

variable "interviewer_concurrency" {
  description = "Số request đồng thời tối đa trên một bản sao interviewer."
  type        = number
  default     = 20
}

variable "evaluator_cpu" {
  description = "CPU của evaluator."
  type        = string
  default     = "2"
}

variable "evaluator_memory" {
  description = "RAM của evaluator (nạp model embedding Xenova/bge-m3 INT8 khoảng 570 MB)."
  type        = string
  default     = "3Gi"
}

variable "evaluator_max_instances" {
  description = "Số bản sao tối đa của evaluator (trần chi phí)."
  type        = number
  default     = 1
}

variable "evaluator_concurrency" {
  description = "Số request (drain/sweep) đồng thời tối đa trên một bản sao evaluator. Nhỏ vì mỗi request chạy job LLM nặng."
  type        = number
  default     = 2
}

variable "worker_concurrency" {
  description = "WORKER_CONCURRENCY của evaluator: số job chạy song song trong một tiến trình."
  type        = number
  default     = 2
}

variable "evaluator_gcs_mount_options" {
  description = "Cờ gcsfuse thêm cho hai volume GCS của evaluator (không có dấu gạch đầu). Container chạy uid 10001 nên cần uid/gid khớp để ghi được vào bucket cache."
  type        = list(string)
  default     = ["implicit-dirs", "uid=10001", "gid=10001"]
}

# ------------------------------------------------------------------------------------------
# Cấu hình ứng dụng (biến môi trường, không phải bí mật)
# ------------------------------------------------------------------------------------------
variable "allowed_origins" {
  description = "ALLOWED_ORIGINS của interviewer. Để trống thì mặc định https://<project_id>.web.app (Firebase Hosting)."
  type        = list(string)
  default     = []
}

variable "trusted_proxy_hops" {
  description = "TRUSTED_PROXY_HOPS: số proxy tin cậy phía trước interviewer (Firebase Hosting + Google Front End). 2 là ước đoán, PHẢI đo thực tế sau khi deploy (infra/README.md, mục kiểm tra IP)."
  type        = number
  default     = 2

  validation {
    condition     = var.trusted_proxy_hops >= 0 && var.trusted_proxy_hops <= 3
    error_message = "trusted_proxy_hops phải nằm trong 0..3 (giới hạn của Settings)."
  }
}

variable "agent1_model" {
  description = "Tên model Gemini cho Agent 1 (lập kế hoạch, rubric, chấm điểm). Bắt buộc, không có mặc định."
  type        = string
}

variable "agent2_model" {
  description = "Tên model Gemini cho Agent 2 (hỏi từng lượt). Bắt buộc, không có mặc định."
  type        = string
}

variable "extractor_model" {
  description = "Tên model Gemini cho việc tách nhu cầu từ JD và trích CV."
  type        = string
}

variable "stt_model" {
  description = "Tên model STT của Groq."
  type        = string
  default     = "whisper-large-v3"
}

variable "embedding_model" {
  description = "Model embedding fastembed của evaluator."
  type        = string
  default     = "Xenova/bge-m3"
}

# ------------------------------------------------------------------------------------------
# Cloud Tasks và Cloud Scheduler
# ------------------------------------------------------------------------------------------
variable "tasks_max_dispatches_per_second" {
  description = "Tốc độ đẩy task tối đa của hàng đợi."
  type        = number
  default     = 5
}

variable "tasks_max_concurrent_dispatches" {
  description = "Số task chạy đồng thời tối đa (van giãn tải cho evaluator và provider LLM)."
  type        = number
  default     = 4
}

variable "service_open_hour" {
  description = "Giờ mở cửa (giờ Việt Nam, 0..23). Đặt cùng service_close_hour thì database chỉ bật trong khung giờ này. Để null cả hai thì mở cả ngày."
  type        = number
  default     = null
}

variable "service_close_hour" {
  description = "Giờ đóng cửa (giờ Việt Nam, 1..24; 24 là nửa đêm). Database tắt sau đó 15 phút để chấm điểm nốt và dọn dữ liệu."
  type        = number
  default     = null
}

variable "scheduler_schedule" {
  description = "Lịch gọi /internal/sweep (cron) khi mở cả ngày. Có giờ mở cửa thì lịch tự suy ra từ khung giờ (local.sweep_schedule)."
  type        = string
  default     = "0 * * * *"
}

variable "scheduler_time_zone" {
  description = "Múi giờ của Cloud Scheduler. Giờ mở cửa của ứng dụng cố định theo giờ Việt Nam nên đừng đổi khi có giờ mở cửa."
  type        = string
  default     = "Asia/Ho_Chi_Minh"
}

# ------------------------------------------------------------------------------------------
# Khác
# ------------------------------------------------------------------------------------------
variable "buckets_force_destroy" {
  description = "Cho phép xóa bucket còn object khi destroy. Prod để false."
  type        = bool
  default     = false
}
