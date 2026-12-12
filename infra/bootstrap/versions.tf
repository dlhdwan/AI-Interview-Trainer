# Bootstrap: chạy tay MỘT LẦN (bằng tài khoản người dùng đủ quyền) để tạo những thứ mà các môi trường
# cần có trước: bucket lưu state, Artifact Registry, Workload Identity Federation cho GitHub Actions.
#
# Cố ý dùng backend LOCAL: bucket state chưa tồn tại nên chưa thể lưu state lên đó. File
# terraform.tfstate sinh ra cạnh thư mục này (đã bị gitignore); hãy sao lưu nó ở nơi an toàn. Có thể
# chuyển sang backend GCS sau bằng `terraform init -migrate-state` nếu muốn.
terraform {
  required_version = ">= 1.9"

  required_providers {
    google = {
      source  = "hashicorp/google"
      version = "~> 7.0"
    }
  }
}

provider "google" {
  project = var.project_id
  region  = var.region
}
