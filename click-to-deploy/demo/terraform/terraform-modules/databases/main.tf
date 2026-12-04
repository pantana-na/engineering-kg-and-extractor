resource "google_spanner_instance" "okf_knowledge_spanner" {
  project          = var.project_id
  name             = var.spanner_instance_id
  config           = "regional-${var.region}"
  display_name     = "OKF Knowledge Graph"
  processing_units = var.spanner_processing_units
  edition          = "ENTERPRISE"
  labels           = var.common_labels
}

resource "google_spanner_database" "okf_knowledge_graph" {
  project             = var.project_id
  instance            = google_spanner_instance.okf_knowledge_spanner.name
  name                = var.spanner_database_id
  deletion_protection = false
}

resource "google_spanner_database_iam_member" "runtime_spanner_user" {
  project  = var.project_id
  instance = google_spanner_instance.okf_knowledge_spanner.name
  database = google_spanner_database.okf_knowledge_graph.name
  role     = "roles/spanner.databaseUser"
  member   = "serviceAccount:${var.runtime_sa_email}"
}
