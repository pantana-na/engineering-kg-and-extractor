resource "google_artifact_registry_repository" "okf_workbench" {
  project       = var.project_id
  location      = var.region
  repository_id = var.artifact_registry_repo
  format        = "DOCKER"
  description   = "Unified container image for okf-engineering-workbench & okf-pipeline-job (Demo 2403)"
  labels        = var.common_labels
}

resource "null_resource" "build_workbench_image" {
  triggers = {
    dockerfile_sha        = filesha256("${var.repo_root}/Dockerfile")
    pyproject_sha         = filesha256("${var.repo_root}/pyproject.toml")
    image_uri             = var.image_uri
    cloudbuild_bucket_iam = var.cloudbuild_bucket_iam_ready
    iam_propagation_ready = var.iam_propagation_ready
  }

  provisioner "local-exec" {
    command = <<-EOT
      gcloud builds submit "${var.repo_root}" \
        --project="${var.project_id}" \
        --region="${var.region}" \
        --service-account="projects/${var.project_id}/serviceAccounts/${var.cloudbuild_sa_email}" \
        --gcs-source-staging-dir="gs://${var.gcs_bucket_name}/_cloudbuild/source" \
        --gcs-log-dir="gs://${var.gcs_bucket_name}/_cloudbuild/logs" \
        --tag="${var.image_uri}" \
        --quiet
    EOT
  }

  depends_on = [
    google_artifact_registry_repository.okf_workbench,
  ]
}

resource "google_cloud_run_v2_job" "okf_pipeline_job" {
  project             = var.project_id
  name                = var.pipeline_job_name
  location            = var.region
  deletion_protection = false
  labels              = var.common_labels

  template {
    task_count = 1
    template {
      service_account = var.runtime_sa_email
      timeout         = "86400s"
      max_retries     = 1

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
        image   = var.image_uri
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
          name  = "SPANNER_TWIN_ANOMALY_MODEL"
          value = var.spanner_twin_anomaly_model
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
  ]
}

resource "google_cloud_run_v2_job_iam_member" "workbench_run_job" {
  project  = var.project_id
  location = var.region
  name     = google_cloud_run_v2_job.okf_pipeline_job.name
  role     = "roles/run.developer"
  member   = "serviceAccount:${var.runtime_sa_email}"
}

# Upload raw PDFs + pre-extracted OKF .md bundle + vision cache, apply Spanner DDL v2,
# and run okf-pipeline-job (JOB_MODE=sync) so Spanner & Dataplex are populated out-of-the-box.
resource "null_resource" "seed_gcs_and_spanner" {
  triggers = {
    seed_enabled          = tostring(var.seed_preextracted_data)
    okf_bundle_sha        = fileexists("${var.seed_data_dir}/okf_bundle.tar.gz") ? filesha256("${var.seed_data_dir}/okf_bundle.tar.gz") : "none"
    vision_cache_sha      = fileexists("${var.seed_data_dir}/vision_cache.tar.gz") ? filesha256("${var.seed_data_dir}/vision_cache.tar.gz") : "none"
    schema_sha            = filesha256("${var.repo_root}/query_agent/spanner/schema.sql")
    job_id                = google_cloud_run_v2_job.okf_pipeline_job.id
    runtime_bucket_iam    = var.runtime_bucket_iam_ready
    runtime_spanner_iam   = var.runtime_spanner_iam_ready
    iam_propagation_ready = var.iam_propagation_ready
  }

  provisioner "local-exec" {
    command = "bash \"${var.scripts_dir}/seed_gcs_and_spanner.sh\""
    environment = {
      PROJECT_ID                 = var.project_id
      REGION                     = var.region
      GCS_BUCKET                 = var.gcs_bucket_name
      RAW_PREFIX                 = "reference/raw"
      OKF_PREFIX                 = var.gcs_okf_prefix
      SPANNER_INSTANCE_ID        = var.spanner_instance_name
      SPANNER_DATABASE_ID        = var.spanner_database_name
      SPANNER_TWIN_ANOMALY_MODEL = var.spanner_twin_anomaly_model
      PIPELINE_JOB_NAME          = google_cloud_run_v2_job.okf_pipeline_job.name
      SEED_PREEXTRACTED_DATA     = tostring(var.seed_preextracted_data)
      REPO_ROOT                  = var.repo_root
      SEED_DATA_DIR              = var.seed_data_dir
    }
  }

  depends_on = [
    google_cloud_run_v2_job.okf_pipeline_job,
    google_cloud_run_v2_job_iam_member.workbench_run_job,
  ]
}
