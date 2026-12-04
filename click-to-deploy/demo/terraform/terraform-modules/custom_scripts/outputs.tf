output "pipeline_job_name" {
  description = "Cloud Run Job name for batch extraction and Spanner/Dataplex sync"
  value       = google_cloud_run_v2_job.okf_pipeline_job.name
}

output "seeding_complete_id" {
  description = "Resource ID confirming GCS, Spanner DDL, and pipeline seeding completed"
  value       = null_resource.seed_gcs_and_spanner.id
}
