# ==============================================================================
# Argolis Click-to-Deploy Terraform Automation — Demo 2403
# Plant Engineering Knowledge Graph: P&IDs & Engineering Docs -> Graph-RAG & Catalog
#
# Complies with:
#   - SPEC-20261124-GO-DEMOS-CLICK-TO-DEPLOY
#   - Google Cloud WAF (6 Pillars) & SAIF 2.0
#   - Rule 10 (Zero allUsers, Pattern 1B Direct Cloud Run Native IAP)
#   - Argolis Domain Restricted Sharing (constraints/iam.allowedPolicyMemberDomains):
#     Dynamically grants IAP access to `domain:<deployer-argolis-org-domain>`
#     unless explicitly overridden via `var.iap_access_members`.
# ==============================================================================

terraform {
  required_version = ">= 1.5.0"
  required_providers {
    google = {
      source  = "hashicorp/google"
      version = "~> 6.0"
    }
    google-beta = {
      source  = "hashicorp/google-beta"
      version = "~> 6.0"
    }
    external = {
      source  = "hashicorp/external"
      version = "~> 2.3"
    }
    null = {
      source  = "hashicorp/null"
      version = "~> 3.2"
    }
    time = {
      source  = "hashicorp/time"
      version = "~> 0.12"
    }
  }
}

provider "google" {
  project = var.project_id
  region  = var.region
}

provider "google-beta" {
  project = var.project_id
  region  = var.region
}

data "google_project" "current" {
  project_id = var.project_id
}

# Dynamically resolve the deploying project's GCP Organization domain (e.g., domain:<ce-ldap>.altostrat.com)
# so Click-to-Deploy works in ANY Argolis org without hardcoding a specific user/org domain.
data "external" "argolis_org_domain" {
  program = ["bash", "${path.module}/scripts/resolve_org_domain.sh"]
  query = {
    project_id = var.project_id
  }
}

locals {
  repo_root     = abspath("${path.module}/..")
  seed_data_dir = abspath("${path.module}/seed_data")
  bucket_name   = var.bucket_name != "" ? var.bucket_name : "${var.project_id}-okf-knowledge"
  image_uri     = "${var.region}-docker.pkg.dev/${var.project_id}/${var.artifact_registry_repo}/${var.unified_web_service_name}:latest"

  # Resolve IAP accessor list: explicit override if supplied, else dynamically resolved deployer org domain
  auto_iap_member      = try(data.external.argolis_org_domain.result["iap_member"], "")
  resolved_iap_members = length(var.iap_access_members) > 0 ? var.iap_access_members : (local.auto_iap_member != "" ? [local.auto_iap_member] : [])

  iap_jwt_audience = "/projects/${data.google_project.current.number}/locations/${var.region}/services/${var.unified_web_service_name}"

  common_labels = {
    env         = "demo"
    demo_id     = "2403"
    service     = "okf-engineering-workbench"
    owner       = "cloud-gtm-demo"
    cost_center = var.cost_center
    managed_by  = "click-to-deploy-terraform"
  }

  required_apis = toset([
    "run.googleapis.com",
    "cloudbuild.googleapis.com",
    "artifactregistry.googleapis.com",
    "aiplatform.googleapis.com",
    "spanner.googleapis.com",
    "storage.googleapis.com",
    "dataplex.googleapis.com",
    "datalineage.googleapis.com",
    "iap.googleapis.com",
    "compute.googleapis.com",
    "iam.googleapis.com",
    "serviceusage.googleapis.com",
    "cloudresourcemanager.googleapis.com",
    "modelarmor.googleapis.com",
    "dlp.googleapis.com",
    "logging.googleapis.com",
    "monitoring.googleapis.com",
    "cloudtrace.googleapis.com",
    "secretmanager.googleapis.com",
  ])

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

# ------------------------------------------------------------------------------
# 1. Enable Required Google Cloud APIs & Service Identities (Spanner, IAP)
# ------------------------------------------------------------------------------
resource "google_project_service" "required_apis" {
  for_each           = var.enable_apis ? local.required_apis : toset([])
  project            = var.project_id
  service            = each.value
  disable_on_destroy = false
}

resource "google_project_service_identity" "iap_sa" {
  provider   = google-beta
  project    = var.project_id
  service    = "iap.googleapis.com"
  depends_on = [google_project_service.required_apis]
}

resource "google_project_service_identity" "spanner_sa" {
  provider   = google-beta
  project    = var.project_id
  service    = "spanner.googleapis.com"
  depends_on = [google_project_service.required_apis]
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

# ------------------------------------------------------------------------------
# 2. Dedicated VPC, Subnet (Private Google Access) & Cloud NAT for Direct Egress
# ------------------------------------------------------------------------------
resource "google_compute_network" "workbench_vpc" {
  count                   = var.enable_vpc_direct_egress ? 1 : 0
  project                 = var.project_id
  name                    = var.vpc_network_name
  auto_create_subnetworks = false
  depends_on              = [google_project_service.required_apis]
}

resource "google_compute_subnetwork" "workbench_subnet" {
  count                    = var.enable_vpc_direct_egress ? 1 : 0
  project                  = var.project_id
  name                     = var.vpc_subnet_name
  region                   = var.region
  network                  = google_compute_network.workbench_vpc[0].id
  ip_cidr_range            = var.vpc_subnet_cidr
  private_ip_google_access = true
}

resource "google_compute_router" "workbench_router" {
  count   = var.enable_vpc_direct_egress ? 1 : 0
  project = var.project_id
  name    = "${var.vpc_network_name}-router"
  region  = var.region
  network = google_compute_network.workbench_vpc[0].id
}

resource "google_compute_router_nat" "workbench_nat" {
  count                              = var.enable_vpc_direct_egress ? 1 : 0
  project                            = var.project_id
  name                               = "${var.vpc_network_name}-nat"
  router                             = google_compute_router.workbench_router[0].name
  region                             = var.region
  nat_ip_allocate_option             = "AUTO_ONLY"
  source_subnetwork_ip_ranges_to_nat = "ALL_SUBNETWORKS_ALL_IP_RANGES"
}

# ------------------------------------------------------------------------------
# 3. Dedicated Least-Privilege Runtime Service Account & IAM Bindings
# ------------------------------------------------------------------------------
resource "google_service_account" "okf_workbench_sa" {
  project      = var.project_id
  account_id   = "okf-workbench"
  display_name = "OKF Unified Engineering Workbench Runtime SA (Demo 2403)"
  depends_on   = [google_project_service.required_apis]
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
  depends_on   = [google_project_service.required_apis]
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

# ------------------------------------------------------------------------------
# 4. Artifact Registry + Cloud Build Unified Container Image
# ------------------------------------------------------------------------------
resource "google_artifact_registry_repository" "okf_workbench" {
  project       = var.project_id
  location      = var.region
  repository_id = var.artifact_registry_repo
  format        = "DOCKER"
  description   = "Unified container image for okf-engineering-workbench & okf-pipeline-job (Demo 2403)"
  labels        = local.common_labels
  depends_on    = [google_project_service.required_apis]
}

resource "null_resource" "build_workbench_image" {
  triggers = {
    dockerfile_sha = filesha256("${local.repo_root}/Dockerfile")
    pyproject_sha  = filesha256("${local.repo_root}/pyproject.toml")
    image_uri      = local.image_uri
  }

  provisioner "local-exec" {
    command = <<-EOT
      gcloud builds submit "${local.repo_root}" \
        --project="${var.project_id}" \
        --region="${var.region}" \
        --service-account="projects/${var.project_id}/serviceAccounts/${google_service_account.okf_cloudbuild_sa.email}" \
        --gcs-source-staging-dir="gs://${google_storage_bucket.okf_knowledge_bucket.name}/_cloudbuild/source" \
        --gcs-log-dir="gs://${google_storage_bucket.okf_knowledge_bucket.name}/_cloudbuild/logs" \
        --tag="${local.image_uri}" \
        --quiet
    EOT
  }

  depends_on = [
    google_artifact_registry_repository.okf_workbench,
    google_storage_bucket_iam_member.cloudbuild_bucket_admin,
    time_sleep.wait_iam_propagation,
  ]
}

# ------------------------------------------------------------------------------
# 5. GCS Knowledge Bucket & Cloud Spanner Enterprise Database
# ------------------------------------------------------------------------------
resource "google_storage_bucket" "okf_knowledge_bucket" {
  project                     = var.project_id
  name                        = local.bucket_name
  location                    = var.region
  force_destroy               = true
  uniform_bucket_level_access = true
  labels                      = local.common_labels

  versioning {
    enabled = true
  }

  lifecycle_rule {
    action {
      type = "Delete"
    }
    condition {
      num_newer_versions = 5
      with_state         = "ARCHIVED"
    }
  }

  depends_on = [google_project_service.required_apis]
}

resource "google_storage_bucket_iam_member" "runtime_bucket_admin" {
  bucket = google_storage_bucket.okf_knowledge_bucket.name
  role   = "roles/storage.objectAdmin"
  member = "serviceAccount:${google_service_account.okf_workbench_sa.email}"
}

resource "google_storage_bucket_iam_member" "cloudbuild_bucket_admin" {
  bucket = google_storage_bucket.okf_knowledge_bucket.name
  role   = "roles/storage.objectAdmin"
  member = "serviceAccount:${google_service_account.okf_cloudbuild_sa.email}"
}

resource "google_spanner_instance" "okf_knowledge_spanner" {
  project          = var.project_id
  name             = var.spanner_instance_id
  config           = "regional-${var.region}"
  display_name     = "OKF Knowledge Graph"
  processing_units = var.spanner_processing_units
  edition          = "ENTERPRISE"
  labels           = local.common_labels
  depends_on       = [google_project_service.required_apis]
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
  member   = "serviceAccount:${google_service_account.okf_workbench_sa.email}"
}

# ------------------------------------------------------------------------------
# 6. Cloud Run Batch Job (`okf-pipeline-job`) & Automated Pre-Extracted Seeding
# ------------------------------------------------------------------------------
resource "google_cloud_run_v2_job" "okf_pipeline_job" {
  project             = var.project_id
  name                = var.pipeline_job_name
  location            = var.region
  deletion_protection = false
  labels              = local.common_labels

  template {
    task_count = 1
    template {
      service_account = google_service_account.okf_workbench_sa.email
      timeout         = "86400s"
      max_retries     = 1

      dynamic "vpc_access" {
        for_each = var.enable_vpc_direct_egress ? [1] : []
        content {
          egress = "ALL_TRAFFIC"
          network_interfaces {
            network    = google_compute_network.workbench_vpc[0].name
            subnetwork = google_compute_subnetwork.workbench_subnet[0].name
          }
        }
      }

      containers {
        image   = local.image_uri
        command = ["python", "-m", "scripts.pipeline_job_runner"]

        resources {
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
          name  = "GOOGLE_CLOUD_LOCATION"
          value = var.region
        }
        env {
          name  = "GOOGLE_GENAI_USE_VERTEXAI"
          value = "true"
        }
        env {
          name  = "USE_GCS_STORAGE"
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
          name  = "SPANNER_NATIVE_EMBEDDING_MODE"
          value = "native_ml_predict"
        }
        env {
          name  = "SPANNER_EMBEDDING_LOCATION"
          value = var.region
        }
        env {
          name  = "EMBEDDING_MODEL"
          value = "text-embedding-005"
        }
        env {
          name  = "SOURCE_GCS_RAW_PREFIX"
          value = "reference/raw"
        }
        env {
          name  = "DESTINATION_GCS_BUCKET"
          value = google_storage_bucket.okf_knowledge_bucket.name
        }
        env {
          name  = "DESTINATION_GCS_PREFIX"
          value = var.gcs_okf_prefix
        }
        env {
          name  = "SPANNER_INSTANCE_ID"
          value = google_spanner_instance.okf_knowledge_spanner.name
        }
        env {
          name  = "SPANNER_DATABASE_ID"
          value = google_spanner_database.okf_knowledge_graph.name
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
          name  = "PIPELINE_JOB_NAME"
          value = var.pipeline_job_name
        }
        env {
          name  = "OUTPUT_BUNDLE_DIR"
          value = "/tmp/okf_bundle"
        }
        env {
          name  = "JOB_STATUS_DIR"
          value = "/tmp/okf_job_status"
        }
      }
    }
  }

  depends_on = [
    null_resource.build_workbench_image,
    google_spanner_database_iam_member.runtime_spanner_user,
    google_storage_bucket_iam_member.runtime_bucket_admin,
  ]
}

resource "google_cloud_run_v2_job_iam_member" "workbench_run_job" {
  project  = var.project_id
  location = var.region
  name     = google_cloud_run_v2_job.okf_pipeline_job.name
  role     = "roles/run.developer"
  member   = "serviceAccount:${google_service_account.okf_workbench_sa.email}"
}

# Upload raw PDFs + pre-extracted OKF .md bundle + vision cache, apply Spanner DDL v2,
# and run okf-pipeline-job (JOB_MODE=sync) so Spanner & Dataplex are populated out-of-the-box.
resource "null_resource" "seed_gcs_and_spanner" {
  triggers = {
    seed_enabled     = tostring(var.seed_preextracted_data)
    okf_bundle_sha   = fileexists("${local.seed_data_dir}/okf_bundle.tar.gz") ? filesha256("${local.seed_data_dir}/okf_bundle.tar.gz") : "none"
    vision_cache_sha = fileexists("${local.seed_data_dir}/vision_cache.tar.gz") ? filesha256("${local.seed_data_dir}/vision_cache.tar.gz") : "none"
    schema_sha       = filesha256("${local.repo_root}/query_agent/spanner/schema.sql")
    job_id           = google_cloud_run_v2_job.okf_pipeline_job.id
  }

  provisioner "local-exec" {
    command = "bash \"${path.module}/scripts/seed_gcs_and_spanner.sh\""
    environment = {
      PROJECT_ID             = var.project_id
      REGION                 = var.region
      GCS_BUCKET             = google_storage_bucket.okf_knowledge_bucket.name
      RAW_PREFIX             = "reference/raw"
      OKF_PREFIX             = var.gcs_okf_prefix
      SPANNER_INSTANCE_ID    = google_spanner_instance.okf_knowledge_spanner.name
      SPANNER_DATABASE_ID    = google_spanner_database.okf_knowledge_graph.name
      PIPELINE_JOB_NAME      = google_cloud_run_v2_job.okf_pipeline_job.name
      SEED_PREEXTRACTED_DATA = tostring(var.seed_preextracted_data)
      REPO_ROOT              = local.repo_root
      SEED_DATA_DIR          = local.seed_data_dir
    }
  }

  depends_on = [
    google_cloud_run_v2_job.okf_pipeline_job,
    google_cloud_run_v2_job_iam_member.workbench_run_job,
    google_spanner_database.okf_knowledge_graph,
    time_sleep.wait_iam_propagation,
  ]
}

# ------------------------------------------------------------------------------
# 7. IAP-Protected Unified Cloud Run Workbench (`okf-engineering-workbench`)
#    WAF Zero-Trust Pattern 1B: Direct Cloud Run Native IAP (Zero allUsers)
# ------------------------------------------------------------------------------
resource "google_cloud_run_v2_service" "okf_engineering_workbench" {
  provider             = google-beta
  project              = var.project_id
  name                 = var.unified_web_service_name
  location             = var.region
  ingress              = "INGRESS_TRAFFIC_ALL"
  invoker_iam_disabled = false
  iap_enabled          = true
  deletion_protection  = false
  labels               = local.common_labels

  template {
    service_account                  = google_service_account.okf_workbench_sa.email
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
          network    = google_compute_network.workbench_vpc[0].name
          subnetwork = google_compute_subnetwork.workbench_subnet[0].name
        }
      }
    }

    containers {
      image = local.image_uri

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
        value = data.google_project.current.number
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
        value = google_storage_bucket.okf_knowledge_bucket.name
      }
      env {
        name  = "DESTINATION_GCS_PREFIX"
        value = var.gcs_okf_prefix
      }
      env {
        name  = "SPANNER_INSTANCE_ID"
        value = google_spanner_instance.okf_knowledge_spanner.name
      }
      env {
        name  = "SPANNER_DATABASE_ID"
        value = google_spanner_database.okf_knowledge_graph.name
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
        value = google_cloud_run_v2_job.okf_pipeline_job.name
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
    null_resource.seed_gcs_and_spanner,
    google_project_service_identity.iap_sa,
  ]
}

# Grant Cloud Run Native IAP Service Agent `roles/run.invoker` (Zero allUsers)
resource "google_cloud_run_v2_service_iam_member" "iap_service_agent_invoker" {
  project  = var.project_id
  location = var.region
  name     = google_cloud_run_v2_service.okf_engineering_workbench.name
  role     = "roles/run.invoker"
  member   = "serviceAccount:${google_project_service_identity.iap_sa.email}"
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
