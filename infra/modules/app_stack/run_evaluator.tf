locals {
  evaluator_secret_env = merge(
    {
      SESSION_DATABASE_URL = "evaluator-session-database-url"
      SEALED_DATABASE_URL  = "sealed-database-url"
      BYOK_ENCRYPTION_KEY  = "byok-encryption-key"
    },
    # Chỉ ở production (xem secrets.tf: evaluator_needs_salt).
    local.evaluator_needs_salt ? { RATE_LIMIT_IP_SALT = "rate-limit-ip-salt" } : {},
    var.enable_llm_api_key_secret ? { LLM_API_KEY = "llm-api-key" } : {},
  )

  # URL xác định của Cloud Run: https://<service>-<số project>.<region>.run.app. Cloud Run chấp nhận
  # mọi URL của service làm audience OIDC. Dùng thay cho `.uri` để evaluator tự trỏ về mình mà
  # không tạo vòng phụ thuộc Terraform. Output `evaluator_uri` vẫn là `.uri` thật để đối chiếu.
  evaluator_url = var.deploy_workloads ? "https://evaluator-${data.google_project.this[0].number}.${var.region}.run.app" : ""

  vector_db_mount_path = "/app/data/vector_db"
  cache_mount_path     = "/app/data/cache/fastembed"
}

# evaluator chạy như một HTTP app (src.worker.http_app): Cloud Tasks gọi /internal/tasks/drain,
# Cloud Scheduler gọi /internal/sweep. Chỉ nhận lưu lượng nội bộ, không có allUsers.
resource "google_cloud_run_v2_service" "evaluator" {
  count = var.deploy_workloads ? 1 : 0

  project             = var.project_id
  location            = var.region
  name                = "evaluator"
  ingress             = "INGRESS_TRAFFIC_INTERNAL_ONLY"
  deletion_protection = var.run_deletion_protection
  labels              = local.labels

  template {
    service_account                  = google_service_account.evaluator.email
    timeout                          = "300s"
    max_instance_request_concurrency = var.evaluator_concurrency
    execution_environment            = "EXECUTION_ENVIRONMENT_GEN2" # bắt buộc cho volume GCS

    scaling {
      min_instance_count = 0
      max_instance_count = var.evaluator_max_instances
    }

    vpc_access {
      egress = "PRIVATE_RANGES_ONLY"
      network_interfaces {
        network    = google_compute_network.main.id
        subnetwork = google_compute_subnetwork.run.id
      }
    }

    # Index RAG: chỉ đọc (chứa keys/traps nên chỉ evaluator mount).
    volumes {
      name = "vector-db"
      gcs {
        bucket        = google_storage_bucket.vector_db.name
        read_only     = true
        mount_options = var.evaluator_gcs_mount_options
      }
    }

    # Cache model embedding: đọc và ghi.
    volumes {
      name = "fastembed-cache"
      gcs {
        bucket        = google_storage_bucket.fastembed_cache.name
        read_only     = false
        mount_options = var.evaluator_gcs_mount_options
      }
    }

    containers {
      image   = var.evaluator_image
      command = ["uvicorn"]
      args = [
        "src.worker.http_app:app",
        "--host", "0.0.0.0",
        "--port", "8080",
        "--no-access-log",
        "--no-proxy-headers",
      ]

      ports {
        container_port = 8080
      }

      resources {
        limits = {
          cpu    = var.evaluator_cpu
          memory = var.evaluator_memory
        }
        cpu_idle          = true
        startup_cpu_boost = true
      }

      volume_mounts {
        name       = "vector-db"
        mount_path = local.vector_db_mount_path
      }
      volume_mounts {
        name       = "fastembed-cache"
        mount_path = local.cache_mount_path
      }

      # Lifespan nạp model embedding và index trước khi cổng mở, nên lần khởi động lạnh có thể lâu:
      # cho tối đa 240 giây (giới hạn của startup probe).
      startup_probe {
        http_get {
          path = "/healthz"
        }
        period_seconds    = 10
        timeout_seconds   = 5
        failure_threshold = 24
      }

      env {
        name  = "APP_ENV"
        value = var.app_env
      }
      env {
        name  = "DB_POOL_MAX_SIZE"
        value = tostring(var.db_pool_max_size)
      }
      env {
        name  = "SESSION_TTL_HOURS"
        value = tostring(local.session_ttl_hours)
      }
      env {
        name  = "BYOK_ENABLED"
        value = "true"
      }
      env {
        name  = "LLM_PROVIDER"
        value = "gemini"
      }
      env {
        name  = "AGENT1_MODEL"
        value = var.agent1_model
      }
      env {
        name  = "AGENT2_MODEL"
        value = var.agent2_model
      }
      env {
        name  = "EXTRACTOR_MODEL"
        value = var.extractor_model
      }
      env {
        name  = "EMBEDDING_PROVIDER"
        value = "fastembed"
      }
      env {
        name  = "EMBEDDING_MODEL"
        value = var.embedding_model
      }
      env {
        name  = "EMBEDDING_CACHE_DIR"
        value = local.cache_mount_path
      }
      # huggingface_hub cần chỗ ghi log và chunk cache; trỏ vào volume cache (như docker-compose.yml).
      env {
        name  = "HF_HOME"
        value = "${local.cache_mount_path}/huggingface"
      }
      env {
        name  = "VECTOR_DB_DIR"
        value = local.vector_db_mount_path
      }
      # Khuôn mẫu hỏi xoáy dự án nằm ở gốc bucket vector_db (xem infra/README.md, bước upload).
      env {
        name  = "PROBING_PATTERNS_FILE"
        value = "${local.vector_db_mount_path}/project_probing_patterns.json"
      }
      env {
        name  = "WORKER_CONCURRENCY"
        value = tostring(var.worker_concurrency)
      }
      # Settings ở production đòi ALLOWED_ORIGINS, COOKIE_SECURE=true và RATE_LIMIT_IP_SALT cho mọi
      # dịch vụ (evaluator không dùng chúng; muối IP lấy từ secret bên dưới).
      env {
        name  = "ALLOWED_ORIGINS"
        value = join(",", local.allowed_origins)
      }
      env {
        name  = "COOKIE_SECURE"
        value = "true"
      }

      # evaluator tự tạo Cloud Task hẹn giờ khi job được hẹn thử lại (backoff).
      env {
        name  = "TASK_DISPATCHER"
        value = "cloud_tasks"
      }
      env {
        name  = "CLOUD_TASKS_PROJECT"
        value = var.project_id
      }
      env {
        name  = "CLOUD_TASKS_LOCATION"
        value = var.region
      }
      env {
        name  = "CLOUD_TASKS_QUEUE"
        value = google_cloud_tasks_queue.evaluator.name
      }
      # URL của chính nó: không thể tham chiếu `.uri` của chính resource này (vòng phụ thuộc), nên
      # dùng URL xác định theo số project (xem local.evaluator_url).
      env {
        name  = "EVALUATOR_INTERNAL_URL"
        value = local.evaluator_url
      }
      env {
        name  = "CLOUD_TASKS_OIDC_SERVICE_ACCOUNT"
        value = google_service_account.tasks_invoker.email
      }

      dynamic "env" {
        for_each = local.evaluator_secret_env
        content {
          name = env.key
          value_source {
            secret_key_ref {
              secret  = google_secret_manager_secret.this[env.value].secret_id
              version = "latest"
            }
          }
        }
      }
    }
  }

  depends_on = [
    google_secret_manager_secret_iam_member.accessor,
    google_storage_bucket_iam_member.evaluator_reads_vector_db,
    google_storage_bucket_iam_member.evaluator_uses_cache,
    google_cloud_tasks_queue_iam_member.evaluator_enqueuer,
    google_service_account_iam_member.evaluator_acts_as_tasks_invoker,
    google_sql_database.interview,
    google_sql_database.sealed,
  ]
}
