# Module app_stack: toàn bộ hạ tầng GCP của một môi trường (staging hoặc prod), mỗi môi trường
# một GCP project riêng. Chỉ dùng provider `google` (không cần `google-beta`).
terraform {
  required_version = ">= 1.9"

  required_providers {
    google = {
      source  = "hashicorp/google"
      version = "~> 7.0"
    }
  }
}
