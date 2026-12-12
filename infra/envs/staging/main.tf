# Môi trường staging: gọi module app_stack. Provider ghim phiên bản trong module; ở đây chỉ cấu hình
# project và region.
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

module "app_stack" {
  source = "../../modules/app_stack"

  project_id  = var.project_id
  region      = var.region
  environment = "staging"
  app_env     = "staging"

  deploy_workloads   = var.deploy_workloads
  enable_db_init_job = var.enable_db_init_job

  interviewer_image            = var.interviewer_image
  evaluator_image              = var.evaluator_image
  artifact_registry_project_id = var.artifact_registry_project_id
  artifact_registry_repository = var.artifact_registry_repository

  agent1_model    = var.agent1_model
  agent2_model    = var.agent2_model
  extractor_model = var.extractor_model

  enable_llm_api_key_secret = var.enable_llm_api_key_secret
  enable_stt_api_key_secret = var.enable_stt_api_key_secret

  allowed_origins    = var.allowed_origins
  trusted_proxy_hops = var.trusted_proxy_hops

  # Khác biệt của staging.
  sql_tier                  = var.sql_tier
  sql_deletion_protection   = var.sql_deletion_protection
  run_deletion_protection   = var.run_deletion_protection
  interviewer_max_instances = var.interviewer_max_instances
  evaluator_max_instances   = var.evaluator_max_instances
  buckets_force_destroy     = var.buckets_force_destroy

  service_open_hour  = var.service_open_hour
  service_close_hour = var.service_close_hour
}
