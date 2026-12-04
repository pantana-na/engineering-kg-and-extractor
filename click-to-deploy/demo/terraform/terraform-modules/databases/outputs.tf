output "spanner_instance_name" {
  description = "Provisioned Cloud Spanner Enterprise instance ID"
  value       = google_spanner_instance.okf_knowledge_spanner.name
}

output "spanner_database_name" {
  description = "Provisioned Cloud Spanner database ID"
  value       = google_spanner_database.okf_knowledge_graph.name
}

output "runtime_spanner_iam_ready" {
  description = "IAM binding ID for runtime SA on Spanner database"
  value       = google_spanner_database_iam_member.runtime_spanner_user.id
}
