variable "project_id" {
  type        = string
  description = "Target Google Cloud project ID"
}

variable "region" {
  type        = string
  description = "Target Google Cloud region"
  default     = "asia-southeast1"
}

variable "spanner_instance_id" {
  type        = string
  description = "Cloud Spanner Enterprise instance ID"
  default     = "okf-knowledge-spanner"
}

variable "spanner_database_id" {
  type        = string
  description = "Cloud Spanner database ID"
  default     = "okf_knowledge_graph"
}

variable "spanner_processing_units" {
  type        = number
  description = "Cloud Spanner Enterprise processing units"
  default     = 100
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

variable "iam_propagation_ready" {
  type        = string
  description = "Dependency marker confirming IAM propagation"
  default     = ""
}
