variable "region" {
  description = "Target Google Cloud region for Cloud Run, Cloud Spanner, GCS, Artifact Registry, and Dataplex"
  type        = string
  default     = "asia-southeast1"
}

variable "iap_access_members" {
  description = "Optional explicit IAM members granted roles/iap.httpsResourceAccessor on okf-engineering-workbench (e.g., [\"group:everyone@google.com\"]). When empty, automatically grants access to the deploying project's GCP Organization domain (e.g., domain:<deployer>.altostrat.com) to satisfy Argolis constraints/iam.allowedPolicyMemberDomains."
  type        = list(string)
  default     = []
}

variable "seed_preextracted_data" {
  description = "When true (default), uploads pre-extracted OKF .md bundle (335 files) + cached vision sheets (67 sheets) and automatically executes okf-pipeline-job (JOB_MODE=sync) so Cloud Spanner & Dataplex are populated out-of-the-box."
  type        = bool
  default     = true
}

variable "enable_vpc_direct_egress" {
  description = "Provision dedicated VPC, subnet (Private Google Access), Cloud Router, and Cloud NAT for Cloud Run Direct VPC Egress"
  type        = bool
  default     = true
}

variable "vpc_network_name" {
  description = "VPC network name provisioned when enable_vpc_direct_egress = true"
  type        = string
  default     = "okf-workbench-vpc"
}

variable "vpc_subnet_name" {
  description = "VPC subnetwork name provisioned when enable_vpc_direct_egress = true"
  type        = string
  default     = "okf-workbench-subnet"
}

variable "vpc_subnet_cidr" {
  description = "IPv4 CIDR range for the Direct VPC Egress subnetwork"
  type        = string
  default     = "10.20.0.0/24"
}

variable "artifact_registry_repo" {
  description = "Artifact Registry Docker repository ID for the unified container image"
  type        = string
  default     = "okf-workbench"
}

variable "unified_web_service_name" {
  description = "Cloud Run service name for the IAP-protected Unified Engineering Workbench"
  type        = string
  default     = "okf-engineering-workbench"
}

variable "pipeline_job_name" {
  description = "Cloud Run Job name for batch extraction and Spanner/Dataplex synchronization"
  type        = string
  default     = "okf-pipeline-job"
}

variable "spanner_instance_id" {
  description = "Cloud Spanner Enterprise instance ID"
  type        = string
  default     = "okf-knowledge-spanner"
}

variable "spanner_database_id" {
  description = "Cloud Spanner database ID for OkfKnowledgeGraph"
  type        = string
  default     = "okf_knowledge_graph"
}

variable "spanner_processing_units" {
  description = "Cloud Spanner Enterprise processing units (100 PU minimum)"
  type        = number
  default     = 100
}

variable "bucket_name" {
  description = "Optional custom GCS bucket name (defaults to <project_id>-okf-knowledge)"
  type        = string
  default     = ""
}

variable "gcs_okf_prefix" {
  description = "GCS prefix storing the OKF v0.2 Markdown knowledge bundle"
  type        = string
  default     = "okf-bundles/engineering-kg-demo"
}

variable "extracter_default_model" {
  description = "Default Gemini 4 model for Extractor Studio & batch extraction"
  type        = string
  default     = "gemini-4-carbon"
}

variable "query_default_model" {
  description = "Default Gemini 4 model for Spanner Graph-RAG Query Agent"
  type        = string
  default     = "gemini-4-hydrogen"
}

variable "twin_default_model" {
  description = "Default Gemini 4 model for Live Digital Twin Tier 2 ML.PREDICT & Tier 3 Read-Only RCA"
  type        = string
  default     = "gemini-4-hydrogen"
}

variable "twin_thinking_level" {
  description = "Default Gemini thinking budget for Live Digital Twin AI diagnosis (auto-fallback to LOW)"
  type        = string
  default     = "MEDIUM"
}

variable "spanner_twin_anomaly_model" {
  description = "Vertex AI Gemini model registered in Cloud Spanner remote model OkfTwinAnomalyModel"
  type        = string
  default     = "gemini-4-hydrogen"
}

variable "allowed_gemini_models" {
  description = "Comma-separated allowlist of selectable Gemini 4 models"
  type        = string
  default     = "gemini-4-carbon,gemini-4-hydrogen,gemini-4-argon,gemini-4-neon"
}

variable "cost_center" {
  description = "FinOps cost allocation label"
  type        = string
  default     = "engineering-ai"
}
