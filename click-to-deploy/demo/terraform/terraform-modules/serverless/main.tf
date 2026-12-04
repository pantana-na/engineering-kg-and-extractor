# Dynamically resolve the deploying project's GCP Organization domain (e.g., domain:<ce-ldap>.altostrat.com)
# so Click-to-Deploy works in ANY Argolis org without hardcoding a specific user/org domain.
data "external" "argolis_org_domain" {
  program = ["bash", "${var.scripts_dir}/resolve_org_domain.sh"]
  query = {
    project_id       = var.project_id
    org_id           = var.org_id
    gcp_account_name = var.gcp_account_name
  }
}

locals {
  auto_iap_member      = try(data.external.argolis_org_domain.result["iap_member"], "")
  resolved_iap_members = length(var.iap_access_members) > 0 ? var.iap_access_members : (local.auto_iap_member != "" ? [local.auto_iap_member] : [])
  iap_jwt_audience     = "/projects/${var.project_number}/locations/${var.region}/services/${var.unified_web_service_name}"
}

resource "null_resource" "wait_for_seeding" {
  triggers = {
    seeding_complete_id = var.seeding_complete_id
  }
}

# IAP-Protected Unified Cloud Run Workbench (`okf-engineering-workbench`)
# WAF Zero-Trust Pattern 1B: Direct Cloud Run Native IAP (Zero allUsers)
resource "google_cloud_run_v2_service" "okf_engineering_workbench" {
  provider             = google-beta
  project              = var.project_id
  name                 = var.unified_web_service_name
  location             = var.region
  ingress              = "INGRESS_TRAFFIC_ALL"
  invoker_iam_disabled = false
  iap_enabled          = true
  deletion_protection  = false
  labels               = var.common_labels

  template {
    service_account                  = var.runtime_sa_email
    timeout                          = "3600s"
    max_instance_request_concurrency = 30

    scaling {
      min_instance_count = 0
      max_instance_count = 3
    }

    dynamic "vpc_access" {
      for_each = var.enable_vpc_direct_egress ? [1] : []
      content {
        egress = "ALL_TRAFFIC"
        network_interfaces {
          network    = var.vpc_network_name
          subnetwork = var.vpc_subnet_name
        }
      }
    }

    containers {
      image = var.image_uri

      resources {
        cpu_idle          = false
        startup_cpu_boost = true
        limits = {
          cpu    = "4"
          memory = "8Gi"
        }
      }

      env {
        name  = "DEPLOYMENT_ENV"
        value = "NONPROD"
      }
      env {
        name  = "GOOGLE_CLOUD_PROJECT"
        value = var.project_id
      }
      env {
        name  = "GOOGLE_CLOUD_PROJECT_NUMBER"
        value = var.project_number
      }
      env {
        name  = "GOOGLE_CLOUD_LOCATION"
        value = var.region
      }
      env {
        name  = "GOOGLE_GENAI_USE_VERTEXAI"
        value = "true"
      }
      env {
        name  = "GEMINI_LOCATION"
        value = "global"
      }
      env {
        name  = "GEMINI_MODEL"
        value = var.extracter_default_model
      }
      env {
        name  = "EXTRACTER_DEFAULT_MODEL"
        value = var.extracter_default_model
      }
      env {
        name  = "QUERY_DEFAULT_MODEL"
        value = var.query_default_model
      }
      env {
        name  = "TWIN_DEFAULT_MODEL"
        value = var.twin_default_model
      }
      env {
        name  = "TWIN_THINKING_LEVEL"
        value = var.twin_thinking_level
      }
      env {
        name  = "SPANNER_TWIN_ANOMALY_MODEL"
        value = var.spanner_twin_anomaly_model
      }
      env {
        name  = "TWIN_SIM_RETENTION_HOURS"
        value = "24"
      }
      env {
        name  = "TWIN_LIVE_RETENTION_DAYS"
        value = "30"
      }
      env {
        name  = "TWIN_SIM_ALARM_RETENTION_DAYS"
        value = "7"
      }
      env {
        name  = "TWIN_LIVE_ALARM_RETENTION_DAYS"
        value = "90"
      }
      env {
        name  = "TWIN_SIM_PERSIST_INTERVAL_SECONDS"
        value = "5"
      }
      env {
        name  = "TWIN_LIVE_STALENESS_SECONDS"
        value = "30"
      }
      env {
        name  = "TWIN_SSE_MAX_DURATION_SECONDS"
        value = "300"
      }
      env {
        name  = "TWIN_DIAGNOSE_COOLDOWN_SECONDS"
        value = "10"
      }
      env {
        name  = "ALLOWED_GEMINI_MODELS"
        value = var.allowed_gemini_models
      }
      env {
        name  = "CLOUD_RUN_INGRESS"
        value = "all"
      }
      env {
        name  = "CLOUD_RUN_SECURITY_MODE"
        value = "iap"
      }
      env {
        name  = "CLOUD_RUN_VPC_MODE"
        value = var.enable_vpc_direct_egress ? "direct" : "none"
      }
      env {
        name  = "IAP_JWT_ENFORCEMENT"
        value = "true"
      }
      env {
        name  = "IAP_JWT_AUDIENCE"
        value = local.iap_jwt_audience
      }
      env {
        name  = "EMBEDDING_MODEL"
        value = "text-embedding-005"
      }
      env {
        name  = "SPANNER_NATIVE_EMBEDDING_MODE"
        value = "native_ml_predict"
      }
      env {
        name  = "SPANNER_EMBEDDING_LOCATION"
        value = var.region
      }
      env {
        name  = "USE_GCS_STORAGE"
        value = "true"
      }
      env {
        name  = "SOURCE_GCS_RAW_PREFIX"
        value = "reference/raw"
      }
      env {
        name  = "DESTINATION_GCS_BUCKET"
        value = var.gcs_bucket_name
      }
      env {
        name  = "DESTINATION_GCS_PREFIX"
        value = var.gcs_okf_prefix
      }
      env {
        name  = "SPANNER_INSTANCE_ID"
        value = var.spanner_instance_name
      }
      env {
        name  = "SPANNER_DATABASE_ID"
        value = var.spanner_database_name
      }
      env {
        name  = "DATAPLEX_ENTRY_GROUP_ID"
        value = "okf-knowledge-assets"
      }
      env {
        name  = "DATAPLEX_TAG_TEMPLATE_ID"
        value = "okf-governance-template"
      }
      env {
        name  = "UNIFIED_WEB_SERVICE_NAME"
        value = var.unified_web_service_name
      }
      env {
        name  = "PIPELINE_JOB_NAME"
        value = var.pipeline_job_name
      }
      env {
        name  = "CLOUD_RUN_JOBS_EXECUTION_MODE"
        value = "cloud_run_job"
      }
      env {
        name  = "OUTPUT_BUNDLE_DIR"
        value = "/tmp/okf_bundle"
      }
      env {
        name  = "JOB_STATUS_DIR"
        value = "/tmp/okf_job_status"
      }
      env {
        name  = "APP_MODULE"
        value = "unified_web.server:app"
      }

      liveness_probe {
        http_get {
          path = "/healthz"
        }
        initial_delay_seconds = 10
        period_seconds        = 30
        timeout_seconds       = 5
        failure_threshold     = 3
      }
    }
  }

  depends_on = [
    null_resource.wait_for_seeding,
  ]
}

# Grant Cloud Run Native IAP Service Agent `roles/run.invoker` (Zero allUsers)
resource "google_cloud_run_v2_service_iam_member" "iap_service_agent_invoker" {
  project  = var.project_id
  location = var.region
  name     = google_cloud_run_v2_service.okf_engineering_workbench.name
  role     = "roles/run.invoker"
  member   = "serviceAccount:${var.iap_sa_email}"
}

# Grant IAP HTTPS Resource Accessor to dynamically resolved deployer Argolis org domain
# (or explicit `var.iap_access_members` override) — strictly compliant with Domain Restricted Sharing.
resource "google_iap_web_cloud_run_service_iam_member" "iap_authorized_accessors" {
  provider               = google-beta
  for_each               = toset(local.resolved_iap_members)
  project                = var.project_id
  location               = var.region
  cloud_run_service_name = google_cloud_run_v2_service.okf_engineering_workbench.name
  role                   = "roles/iap.httpsResourceAccessor"
  member                 = each.value

  depends_on = [google_cloud_run_v2_service_iam_member.iap_service_agent_invoker]
}
