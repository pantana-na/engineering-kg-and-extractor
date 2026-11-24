output "workbench_iap_url" {
  description = "Live IAP-protected Cloud Run URL for the Unified Engineering OKF Workbench"
  value       = google_cloud_run_v2_service.okf_engineering_workbench.uri
}

output "iap_authorized_members" {
  description = "Resolved IAM member(s) granted roles/iap.httpsResourceAccessor on the workbench"
  value       = local.resolved_iap_members
}

output "resolved_org_domain" {
  description = "Dynamically resolved GCP Organization domain for the target project"
  value       = data.external.argolis_org_domain.result["org_domain"]
}

output "gcs_bucket_url" {
  description = "GCS bucket URI storing raw PDFs, pre-extracted OKF .md bundle, and vision cache"
  value       = "gs://${google_storage_bucket.okf_knowledge_bucket.name}"
}

output "spanner_instance_id" {
  description = "Provisioned Cloud Spanner Enterprise instance ID"
  value       = google_spanner_instance.okf_knowledge_spanner.name
}

output "spanner_database_id" {
  description = "Provisioned Cloud Spanner database ID (populated via okf-pipeline-job)"
  value       = google_spanner_database.okf_knowledge_graph.name
}

output "pipeline_job_name" {
  description = "Cloud Run Job name for batch extraction and Spanner/Dataplex sync"
  value       = google_cloud_run_v2_job.okf_pipeline_job.name
}

output "runtime_service_account" {
  description = "Dedicated least-privilege runtime service account email"
  value       = google_service_account.okf_workbench_sa.email
}
