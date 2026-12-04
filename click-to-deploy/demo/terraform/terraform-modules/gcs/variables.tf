variable "project_id" {
  type        = string
  description = "Target Google Cloud project ID"
}

variable "region" {
  type        = string
  description = "Target Google Cloud region"
  default     = "asia-southeast1"
}

variable "bucket_name" {
  type        = string
  description = "GCS bucket name for OKF knowledge assets"
}

variable "common_labels" {
  type        = map(string)
  description = "Common FinOps and governance labels"
  default     = {}
}

variable "runtime_sa_email" {
  type        = string
  description = "Dedicated runtime service account email"
}

variable "cloudbuild_sa_email" {
  type        = string
  description = "Dedicated Cloud Build service account email"
}

variable "iam_propagation_ready" {
  type        = string
  description = "Dependency marker confirming IAM propagation"
  default     = ""
}
