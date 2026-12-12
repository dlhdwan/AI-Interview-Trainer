locals {
  labels = {
    app         = "ai-interview-trainer"
    environment = var.environment
    managed_by  = "terraform"
  }
}

# Một instance PostgreSQL 17, chỉ có Private IP, bắt buộc TLS.
#
# Sao lưu: CỐ Ý TẮT sao lưu tự động và PITR. Dữ liệu phiên là dữ liệu tạm đã cam kết xóa sau
# 24 giờ; bản sao lưu giữ lâu hơn sẽ phá cam kết đó (docs/deployment.md, mục 5.2).
# Đánh đổi: mất instance hoặc đĩa hỏng là mất hết phiên đang chạy (người dùng tạo phiên mới).
# Không có dữ liệu nào cần phục hồi, nên chấp nhận.
resource "google_sql_database_instance" "main" {
  project             = var.project_id
  name                = "${var.name_prefix}-pg"
  region              = var.region
  database_version    = "POSTGRES_17"
  deletion_protection = var.sql_deletion_protection

  settings {
    tier                        = var.sql_tier
    edition                     = "ENTERPRISE"
    availability_type           = var.sql_availability_type
    disk_type                   = "PD_SSD"
    disk_size                   = var.sql_disk_size_gb
    disk_autoresize             = true
    deletion_protection_enabled = var.sql_deletion_protection
    user_labels                 = local.labels

    backup_configuration {
      enabled                        = false
      point_in_time_recovery_enabled = false
    }

    ip_configuration {
      ipv4_enabled    = false
      private_network = google_compute_network.main.id
      ssl_mode        = "ENCRYPTED_ONLY"
    }

    # Không ghi câu lệnh SQL vào log (tham số có thể chứa nội dung phiên): tắt log câu lệnh chậm
    # và log_statement. Chỉ giữ log kết nối/ngắt kết nối để truy vết (không có nội dung).
    database_flags {
      name  = "log_statement"
      value = "none"
    }
    database_flags {
      name  = "log_min_duration_statement"
      value = "-1"
    }
    database_flags {
      name  = "log_connections"
      value = "on"
    }
    database_flags {
      name  = "log_disconnections"
      value = "on"
    }

    # Cửa sổ bảo trì: 02:00 sáng chủ nhật giờ Việt Nam = 19:00 UTC thứ bảy (day = 6, tính theo UTC).
    maintenance_window {
      day          = 6
      hour         = 19
      update_track = "stable"
    }
  }

  # Cloud Scheduler bật/tắt máy theo giờ mở cửa (service_hours.tf): apply không được ghi đè trạng thái.
  lifecycle {
    ignore_changes = [settings[0].activation_policy]
  }

  depends_on = [google_service_networking_connection.psa]
}

# Hai database tách biệt: phiên phỏng vấn (interviewer đọc/ghi) và sealed (rubric, chỉ evaluator).
# Role `interviewer_app`, `evaluator_app` và việc REVOKE/GRANT CONNECT do job db-init tạo (không
# đặt mật khẩu trong Terraform vì sẽ nằm trong state).
resource "google_sql_database" "interview" {
  project         = var.project_id
  instance        = google_sql_database_instance.main.name
  name            = "interview"
  deletion_policy = "ABANDON"
}

resource "google_sql_database" "sealed" {
  project         = var.project_id
  instance        = google_sql_database_instance.main.name
  name            = "sealed"
  deletion_policy = "ABANDON"
}
