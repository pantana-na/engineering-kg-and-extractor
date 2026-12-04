variable "project_id" {
  type        = string
  description = "Target Google Cloud project ID"
}

variable "region" {
  type        = string
  description = "Target Google Cloud region"
  default     = "asia-southeast1"
}

variable "enable_vpc_direct_egress" {
  type        = bool
  description = "Provision dedicated VPC, subnet, Cloud Router, and Cloud NAT"
  default     = true
}

variable "vpc_network_name" {
  type        = string
  description = "VPC network name"
  default     = "okf-workbench-vpc"
}

variable "vpc_subnet_name" {
  type        = string
  description = "VPC subnetwork name"
  default     = "okf-workbench-subnet"
}

variable "vpc_subnet_cidr" {
  type        = string
  description = "IPv4 CIDR range for the Direct VPC Egress subnetwork"
  default     = "10.20.0.0/24"
}
