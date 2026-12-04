variable "project_id" {
  type        = string
  description = "Target Google Cloud project ID"
}

variable "project_number" {
  type        = string
  description = "Target Google Cloud project number"
}

variable "org_id" {
  type        = string
  description = "Target Google Cloud Organization ID"
  default     = ""
}

variable "gcp_account_name" {
  type        = string
  description = "Admin identity/user principal for the target Argolis org"
  default     = ""
}

variable "region" {
  type        = string
  description = "Target Google Cloud region"
  default     = "asia-southeast1"
}

variable "scripts_dir" {
  type        = string
  description = "Absolute path to click-to-deploy helper scripts directory"
}

variable "unified_web_service_name" {
  type        = string
  description = "Cloud Run service name for the IAP-protected Unified Engineering Workbench"
  default     = "okf-engineering-workbench"
}

variable "image_uri" {
  type        = string
  description = "Artifact Registry Docker image URI"
}

variable "pipeline_job_name" {
  type        = string
  description = "Cloud Run Job name for batch extraction and Spanner/Dataplex sync"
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
  description = "Attach Cloud Run service to Direct VPC Egress"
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

variable "iap_sa_email" {
  type        = string
  description = "Managed Cloud IAP service agent email"
}

variable "iap_access_members" {
  type        = list(string)
  description = "Optional explicit IAM members granted roles/iap.httpsResourceAccessor"
  default     = []
}

variable "extracter_default_model" {
  type        = string
  description = "Default Gemini 4 model for Extractor Studio"
  default     = "gemini-4-carbon"
}

variable "query_default_model" {
  type        = string
  description = "Default Gemini 4 model for Spanner Graph-RAG Query Agent"
  default     = "gemini-4-hydrogen"
}

variable "twin_default_model" {
  type        = string
  description = "Default Gemini 4 model for Live Digital Twin Tier 2 ML.PREDICT & Tier 3 Read-Only RCA"
  default     = "gemini-4-hydrogen"
}

variable "twin_thinking_level" {
  type        = string
  description = "Default Gemini thinking budget for Live Digital Twin AI diagnosis"
  default     = "MEDIUM"
}

variable "spanner_twin_anomaly_model" {
  type        = string
  description = "Vertex AI Gemini model registered in Cloud Spanner remote model OkfTwinAnomalyModel"
  default     = "gemini-4-hydrogen"
}

variable "allowed_gemini_models" {
  type        = string
  description = "Comma-separated allowlist of selectable Gemini 4 models"
  default     = "gemini-4-carbon,gemini-4-hydrogen,gemini-4-argon,gemini-4-neon"
}

variable "common_labels" {
  type        = map(string)
  description = "Common FinOps and governance labels"
  default     = {}
}

variable "seeding_complete_id" {
  type        = string
  description = "Marker ID confirming GCS/Spanner seeding completed"
  default     = ""
}
