output "workbench_iap_url" {
  description = "Live IAP-protected Cloud Run URL for the Unified Engineering OKF Workbench"
  value       = module.serverless.workbench_iap_url
}

output "iap_authorized_members" {
  description = "Resolved IAM member(s) granted roles/iap.httpsResourceAccessor on the workbench"
  value       = module.serverless.iap_authorized_members
}

output "resolved_org_domain" {
  description = "Dynamically resolved GCP Organization domain for the target project"
  value       = module.serverless.resolved_org_domain
}

output "gcs_bucket_url" {
  description = "GCS bucket URI storing raw PDFs, pre-extracted OKF .md bundle, and vision cache"
  value       = module.gcs.bucket_url
}

output "spanner_instance_id" {
  description = "Provisioned Cloud Spanner Enterprise instance ID"
  value       = module.databases.spanner_instance_name
}

output "spanner_database_id" {
  description = "Provisioned Cloud Spanner database ID (populated via okf-pipeline-job)"
  value       = module.databases.spanner_database_name
}

output "pipeline_job_name" {
  description = "Cloud Run Job name for batch extraction and Spanner/Dataplex sync"
  value       = module.custom_scripts.pipeline_job_name
}

output "runtime_service_account" {
  description = "Dedicated least-privilege runtime service account email"
  value       = module.iam.runtime_sa_email
}
