resource "google_storage_bucket" "okf_knowledge_bucket" {
  project                     = var.project_id
  name                        = var.bucket_name
  location                    = var.region
  force_destroy               = true
  uniform_bucket_level_access = true
  labels                      = var.common_labels

  versioning {
    enabled = true
  }

  lifecycle_rule {
    action {
      type = "Delete"
    }
    condition {
      num_newer_versions = 5
      with_state         = "ARCHIVED"
    }
  }
}

resource "google_storage_bucket_iam_member" "runtime_bucket_admin" {
  bucket = google_storage_bucket.okf_knowledge_bucket.name
  role   = "roles/storage.objectAdmin"
  member = "serviceAccount:${var.runtime_sa_email}"
}

resource "google_storage_bucket_iam_member" "cloudbuild_bucket_admin" {
  bucket = google_storage_bucket.okf_knowledge_bucket.name
  role   = "roles/storage.objectAdmin"
  member = "serviceAccount:${var.cloudbuild_sa_email}"
}
