output "runtime_sa_email" {
  description = "Dedicated least-privilege runtime service account email"
  value       = google_service_account.okf_workbench_sa.email
  depends_on  = [time_sleep.wait_iam_propagation]
}

output "cloudbuild_sa_email" {
  description = "Dedicated least-privilege Cloud Build service account email"
  value       = google_service_account.okf_cloudbuild_sa.email
  depends_on  = [time_sleep.wait_iam_propagation]
}

output "iap_sa_email" {
  description = "Managed Cloud IAP service agent email"
  value       = google_project_service_identity.iap_sa.email
  depends_on  = [time_sleep.wait_iam_propagation]
}

output "iam_propagation_ready" {
  description = "Marker ID emitted after IAM bindings and service identities have propagated"
  value       = time_sleep.wait_iam_propagation.id
}
