# State lưu trên bucket GCS tạo bởi infra/bootstrap. Tên bucket KHÔNG ghi cứng ở đây, truyền khi init:
#   terraform init -backend-config="bucket=<tên-bucket-state>"
terraform {
  backend "gcs" {
    prefix = "envs/staging"
  }
}
