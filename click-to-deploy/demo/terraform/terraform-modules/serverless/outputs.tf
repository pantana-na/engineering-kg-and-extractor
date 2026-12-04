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
