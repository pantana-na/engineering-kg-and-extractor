locals {
  runtime_sa_roles = toset([
    "roles/aiplatform.user",
    "roles/spanner.databaseUser",
    "roles/storage.objectAdmin",
    "roles/run.developer",
    "roles/dataplex.editor",
    "roles/dataplex.catalogEditor",
    "roles/datalineage.editor",
    "roles/logging.logWriter",
    "roles/cloudtrace.agent",
    "roles/artifactregistry.reader",
  ])

  cloudbuild_sa_roles = toset([
    "roles/cloudbuild.builds.builder",
    "roles/artifactregistry.writer",
    "roles/logging.logWriter",
    "roles/storage.objectAdmin",
  ])
}

resource "google_project_service_identity" "iap_sa" {
  provider = google-beta
  project  = var.project_id
  service  = "iap.googleapis.com"
}

resource "google_project_service_identity" "spanner_sa" {
  provider = google-beta
  project  = var.project_id
  service  = "spanner.googleapis.com"
}

# Wait for newly minted GCP service identities (Spanner, IAP) to replicate in IAM
# before binding roles to them on brand-new projects.
resource "time_sleep" "wait_service_identities" {
  create_duration = "30s"
  depends_on = [
    google_project_service_identity.iap_sa,
    google_project_service_identity.spanner_sa,
  ]
}

resource "google_service_account" "okf_workbench_sa" {
  project      = var.project_id
  account_id   = "okf-workbench"
  display_name = "OKF Unified Engineering Workbench Runtime SA (Demo 2403)"
}

resource "google_project_iam_member" "runtime_sa_roles" {
  for_each = local.runtime_sa_roles
  project  = var.project_id
  role     = each.value
  member   = "serviceAccount:${google_service_account.okf_workbench_sa.email}"
}

# Dedicated least-privilege Cloud Build SA (works on fresh Argolis projects where
# iam.automaticIamGrantsForDefaultServiceAccounts disables default SA Editor roles)
resource "google_service_account" "okf_cloudbuild_sa" {
  project      = var.project_id
  account_id   = "okf-cloudbuild"
  display_name = "OKF Cloud Build SA (Demo 2403)"
}

resource "google_project_iam_member" "cloudbuild_sa_roles" {
  for_each = local.cloudbuild_sa_roles
  project  = var.project_id
  role     = each.value
  member   = "serviceAccount:${google_service_account.okf_cloudbuild_sa.email}"
}

# Grant Spanner Service Agent Vertex AI access for native Spanner ML.PREDICT embeddings
resource "google_project_iam_member" "spanner_sa_aiplatform_user" {
  project    = var.project_id
  role       = "roles/aiplatform.user"
  member     = "serviceAccount:${google_project_service_identity.spanner_sa.email}"
  depends_on = [time_sleep.wait_service_identities]
}

resource "time_sleep" "wait_iam_propagation" {
  create_duration = "30s"
  depends_on = [
    google_project_iam_member.runtime_sa_roles,
    google_project_iam_member.cloudbuild_sa_roles,
    google_project_iam_member.spanner_sa_aiplatform_user,
    google_project_service_identity.iap_sa,
  ]
}
