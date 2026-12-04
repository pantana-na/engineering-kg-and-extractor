variable "project_id" {
  type        = string
  description = "Target Google Cloud project ID"
}

variable "region" {
  type        = string
  description = "Target Google Cloud region"
  default     = "asia-southeast1"
}

variable "repo_root" {
  type        = string
  description = "Absolute path to the cloned demo repository root"
}

variable "scripts_dir" {
  type        = string
  description = "Absolute path to click-to-deploy helper scripts directory"
}

variable "seed_data_dir" {
  type        = string
  description = "Absolute path to pre-extracted seed archives directory"
}

variable "artifact_registry_repo" {
  type        = string
  description = "Artifact Registry Docker repository ID"
  default     = "okf-workbench"
}

variable "image_uri" {
  type        = string
  description = "Target Artifact Registry Docker image URI"
}

variable "pipeline_job_name" {
  type        = string
  description = "Cloud Run Job name for batch extraction and Spanner/Dataplex sync"
  default     = "okf-pipeline-job"
}

variable "extracter_default_model" {
  type        = string
  description = "Default Gemini 4 model for Extractor Studio & batch extraction"
  default     = "gemini-4-carbon"
}

variable "spanner_twin_anomaly_model" {
  type        = string
  description = "Vertex AI Gemini model registered in Cloud Spanner remote model OkfTwinAnomalyModel"
  default     = "gemini-4-hydrogen"
}

variable "gcs_bucket_name" {
  type        = string
  description = "GCS knowledge bucket name"
}

variable "gcs_okf_prefix" {
  type        = string
  description = "GCS prefix storing the OKF v0.2 Markdown knowledge bundle"
  default     = "okf-bundles/engineering-kg-demo"
}

variable "spanner_instance_name" {
  type        = string
  description = "Cloud Spanner Enterprise instance ID"
}

variable "spanner_database_name" {
  type        = string
  description = "Cloud Spanner database ID"
}

variable "enable_vpc_direct_egress" {
  type        = bool
  description = "Attach Cloud Run Job to Direct VPC Egress"
  default     = true
}

variable "vpc_network_name" {
  type        = string
  description = "VPC network name"
  default     = ""
}

variable "vpc_subnet_name" {
  type        = string
  description = "VPC subnetwork name"
  default     = ""
}

variable "runtime_sa_email" {
  type        = string
  description = "Dedicated runtime service account email"
}

variable "cloudbuild_sa_email" {
  type        = string
  description = "Dedicated Cloud Build service account email"
}

variable "seed_preextracted_data" {
  type        = bool
  description = "Upload pre-extracted OKF bundle and run sync job"
  default     = true
}

variable "common_labels" {
  type        = map(string)
  description = "Common FinOps and governance labels"
  default     = {}
}

variable "iam_propagation_ready" {
  type        = string
  description = "Dependency marker confirming IAM propagation"
  default     = ""
}

variable "cloudbuild_bucket_iam_ready" {
  type        = string
  description = "Dependency marker confirming Cloud Build bucket IAM binding"
  default     = ""
}

variable "runtime_bucket_iam_ready" {
  type        = string
  description = "Dependency marker confirming runtime bucket IAM binding"
  default     = ""
}

variable "runtime_spanner_iam_ready" {
  type        = string
  description = "Dependency marker confirming runtime Spanner IAM binding"
  default     = ""
}
