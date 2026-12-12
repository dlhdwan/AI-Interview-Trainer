# Hai bucket private cho evaluator, mount vào Cloud Run bằng Cloud Storage FUSE (cần gen2).
# interviewer-sa KHÔNG có quyền gì trên hai bucket này: index RAG chứa keys/traps của rubric.

# Index RAG dựng bằng `scripts.ingest_notes` (manifest.json, embeddings.npy, ...) cùng file
# project_probing_patterns.json. evaluator chỉ đọc.
resource "google_storage_bucket" "vector_db" {
  project                     = var.project_id
  name                        = "${var.project_id}-${var.name_prefix}-vector-db"
  location                    = var.region
  storage_class               = "STANDARD"
  uniform_bucket_level_access = true
  public_access_prevention    = "enforced"
  force_destroy               = var.buckets_force_destroy
  labels                      = local.labels

  depends_on = [google_project_service.apis]
}

# Cache model embedding của fastembed (khoảng 570 MB). evaluator đọc và ghi.
resource "google_storage_bucket" "fastembed_cache" {
  project                     = var.project_id
  name                        = "${var.project_id}-${var.name_prefix}-fastembed-cache"
  location                    = var.region
  storage_class               = "STANDARD"
  uniform_bucket_level_access = true
  public_access_prevention    = "enforced"
  force_destroy               = var.buckets_force_destroy
  labels                      = local.labels

  depends_on = [google_project_service.apis]
}

resource "google_storage_bucket_iam_member" "evaluator_reads_vector_db" {
  bucket = google_storage_bucket.vector_db.name
  role   = "roles/storage.objectViewer"
  member = "serviceAccount:${google_service_account.evaluator.email}"
}

resource "google_storage_bucket_iam_member" "evaluator_uses_cache" {
  bucket = google_storage_bucket.fastembed_cache.name
  role   = "roles/storage.objectUser"
  member = "serviceAccount:${google_service_account.evaluator.email}"
}
