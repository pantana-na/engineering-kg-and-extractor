resource "google_compute_network" "workbench_vpc" {
  count                   = var.enable_vpc_direct_egress ? 1 : 0
  project                 = var.project_id
  name                    = var.vpc_network_name
  auto_create_subnetworks = false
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
