output "network_name" {
  description = "Name of the provisioned VPC network (empty when disabled)"
  value       = var.enable_vpc_direct_egress ? google_compute_network.workbench_vpc[0].name : ""
}

output "subnet_name" {
  description = "Name of the provisioned VPC subnetwork (empty when disabled)"
  value       = var.enable_vpc_direct_egress ? google_compute_subnetwork.workbench_subnet[0].name : ""
  depends_on  = [google_compute_router_nat.workbench_nat]
}

output "network_id" {
  description = "Self link / ID of the provisioned VPC network"
  value       = var.enable_vpc_direct_egress ? google_compute_network.workbench_vpc[0].id : ""
}

output "subnet_id" {
  description = "Self link / ID of the provisioned VPC subnetwork"
  value       = var.enable_vpc_direct_egress ? google_compute_subnetwork.workbench_subnet[0].id : ""
}
