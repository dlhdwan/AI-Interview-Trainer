locals {
  allowed_origins = length(var.allowed_origins) > 0 ? var.allowed_origins : ["https://${var.project_id}.web.app"]

  # Biến môi trường lấy từ Secret Manager của interviewer. KHÔNG có SEALED_DATABASE_URL.
  interviewer_secret_env = merge(
    {
      SESSION_DATABASE_URL = "interviewer-session-database-url"
      RATE_LIMIT_IP_SALT   = "rate-limit-ip-salt"
      BYOK_ENCRYPTION_KEY  = "byok-encryption-key"
    },
    var.enable_llm_api_key_secret ? { LLM_API_KEY = "llm-api-key" } : {},
    var.enable_stt_api_key_secret ? { STT_API_KEY = "stt-api-key" } : {},
  )
}

resource "google_cloud_run_v2_service" "interviewer" {
  count = var.deploy_workloads ? 1 : 0

  project             = var.project_id
  location            = var.region
  name                = "interviewer" # cố định: firebase.json rewrite tới đúng tên này
  ingress             = "INGRESS_TRAFFIC_ALL"
  deletion_protection = var.run_deletion_protection
  labels              = local.labels

  template {
    service_account                  = google_service_account.interviewer.email
    timeout                          = "60s" # khớp giới hạn rewrite 60 giây của Firebase Hosting
    max_instance_request_concurrency = var.interviewer_concurrency
    execution_environment            = "EXECUTION_ENVIRONMENT_GEN2"

    scaling {
      min_instance_count = 0
      max_instance_count = var.interviewer_max_instances
    }

    # Direct VPC Egress: chỉ dải IP riêng (Cloud SQL) đi qua VPC, còn lại ra internet trực tiếp.
    vpc_access {
      egress = "PRIVATE_RANGES_ONLY"
      network_interfaces {
        network    = google_compute_network.main.id
        subnetwork = google_compute_subnetwork.run.id
      }
    }

    containers {
      image   = var.interviewer_image
      command = ["uvicorn"]
      args = [
        "src.api.main:app",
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
          cpu    = var.interviewer_cpu
          memory = var.interviewer_memory
        }
        cpu_idle          = true # chỉ tính tiền CPU khi đang xử lý request
        startup_cpu_boost = true
      }

      startup_probe {
        http_get {
          path = "/healthz"
        }
        period_seconds    = 5
        timeout_seconds   = 3
        failure_threshold = 40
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
      dynamic "env" {
        for_each = local.has_service_hours ? {
          SERVICE_OPEN_HOUR  = tostring(local.open_hour)
          SERVICE_CLOSE_HOUR = tostring(local.close_hour)
        } : {}
        content {
          name  = env.key
          value = env.value
        }
      }
      env {
        name  = "BYOK_ENABLED"
        value = "true"
      }
      env {
        name  = "BOT_CHECK_ENABLED"
        value = "false"
      }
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
      env {
        name  = "EVALUATOR_INTERNAL_URL"
        value = local.evaluator_url
      }
      env {
        name  = "CLOUD_TASKS_OIDC_SERVICE_ACCOUNT"
        value = google_service_account.tasks_invoker.email
      }
      env {
        name  = "ALLOWED_ORIGINS"
        value = join(",", local.allowed_origins)
      }
      env {
        name  = "COOKIE_SECURE"
        value = "true"
      }
      env {
        name  = "TRUSTED_PROXY_HOPS"
        value = tostring(var.trusted_proxy_hops)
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
        name  = "STT_PROVIDER"
        value = "groq"
      }
      env {
        name  = "STT_MODEL"
        value = var.stt_model
      }

      dynamic "env" {
        for_each = local.interviewer_secret_env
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
    google_sql_database.interview,
  ]
}
