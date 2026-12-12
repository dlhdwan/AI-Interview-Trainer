# Hai Cloud Run Job chạy một lần, nằm trong VPC để chạm được Private IP của Cloud SQL (laptop thì
# không vào được). Cả hai dùng image interviewer (có psycopg, scripts.migrate và migrations/).

# --- migrate: áp migration của hai database bằng role chủ sở hữu (`postgres`) ---
# URL chủ sở hữu nằm ở secret riêng, chỉ migrate-sa đọc được; interviewer/evaluator không bao giờ
# thấy chúng.
resource "google_cloud_run_v2_job" "migrate" {
  count = var.deploy_workloads ? 1 : 0

  project             = var.project_id
  location            = var.region
  name                = "migrate"
  deletion_protection = var.run_deletion_protection
  labels              = local.labels

  template {
    template {
      service_account       = google_service_account.migrate.email
      max_retries           = 0
      timeout               = "600s"
      execution_environment = "EXECUTION_ENVIRONMENT_GEN2"

      vpc_access {
        egress = "PRIVATE_RANGES_ONLY"
        network_interfaces {
          network    = google_compute_network.main.id
          subnetwork = google_compute_subnetwork.run.id
        }
      }

      containers {
        image   = var.interviewer_image
        command = ["sh", "-c"]
        args    = ["python -m scripts.migrate --database interview && python -m scripts.migrate --database sealed"]

        resources {
          limits = {
            cpu    = "1"
            memory = "512Mi"
          }
        }

        env {
          name = "MIGRATION_INTERVIEW_DATABASE_URL"
          value_source {
            secret_key_ref {
              secret  = google_secret_manager_secret.this["migrate-interview-database-url"].secret_id
              version = "latest"
            }
          }
        }
        env {
          name = "MIGRATION_SEALED_DATABASE_URL"
          value_source {
            secret_key_ref {
              secret  = google_secret_manager_secret.this["migrate-sealed-database-url"].secret_id
              version = "latest"
            }
          }
        }
      }
    }
  }

  depends_on = [google_secret_manager_secret_iam_member.accessor]
}

# --- db-init: tạo role interviewer_app, evaluator_app và phân quyền CONNECT (chạy một lần) ---
# Chọn chạy script Python bằng image interviewer thay vì image postgres:17 từ Docker Hub, vì
# (1) image này đã nằm sẵn trong Artifact Registry, không phụ thuộc registry ngoài; (2) đã có psycopg.
# Script nằm ngay trong cấu hình job (args), không cần mount hay build thêm. Nó không chứa bí mật:
# mật khẩu lấy từ Secret Manager qua biến môi trường.
resource "google_cloud_run_v2_job" "db_init" {
  count = var.deploy_workloads && var.enable_db_init_job ? 1 : 0

  project  = var.project_id
  location = var.region
  name     = "db-init"
  # Job dùng một lần: phải xóa được khi đặt enable_db_init_job = false, kể cả ở prod.
  deletion_protection = false
  labels              = local.labels

  template {
    template {
      service_account       = google_service_account.db_init[0].email
      max_retries           = 0
      timeout               = "300s"
      execution_environment = "EXECUTION_ENVIRONMENT_GEN2"

      vpc_access {
        egress = "PRIVATE_RANGES_ONLY"
        network_interfaces {
          network    = google_compute_network.main.id
          subnetwork = google_compute_subnetwork.run.id
        }
      }

      containers {
        image   = var.interviewer_image
        command = ["python", "-c"]
        args    = [file("${path.module}/scripts/db_init.py")]

        resources {
          limits = {
            cpu    = "1"
            memory = "512Mi"
          }
        }

        env {
          name  = "DB_HOST"
          value = google_sql_database_instance.main.private_ip_address
        }
        env {
          name = "DB_ADMIN_PASSWORD"
          value_source {
            secret_key_ref {
              secret  = google_secret_manager_secret.this["db-admin-password"].secret_id
              version = "latest"
            }
          }
        }
        env {
          name = "DB_INTERVIEWER_PASSWORD"
          value_source {
            secret_key_ref {
              secret  = google_secret_manager_secret.this["db-interviewer-password"].secret_id
              version = "latest"
            }
          }
        }
        env {
          name = "DB_EVALUATOR_PASSWORD"
          value_source {
            secret_key_ref {
              secret  = google_secret_manager_secret.this["db-evaluator-password"].secret_id
              version = "latest"
            }
          }
        }
      }
    }
  }

  depends_on = [
    google_secret_manager_secret_iam_member.accessor,
    google_sql_database.interview,
    google_sql_database.sealed,
  ]
}
