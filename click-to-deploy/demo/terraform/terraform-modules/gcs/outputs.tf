output "bucket_name" {
  description = "GCS knowledge bucket name"
  value       = google_storage_bucket.okf_knowledge_bucket.name
}

output "bucket_url" {
  description = "GCS bucket URI"
  value       = "gs://${google_storage_bucket.okf_knowledge_bucket.name}"
}

output "runtime_bucket_iam_ready" {
  description = "IAM binding ID for runtime SA on knowledge bucket"
  value       = google_storage_bucket_iam_member.runtime_bucket_admin.id
}

output "cloudbuild_bucket_iam_ready" {
  description = "IAM binding ID for Cloud Build SA on knowledge bucket"
  value       = google_storage_bucket_iam_member.cloudbuild_bucket_admin.id
}
