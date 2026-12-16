# Anchor the NAT gateway to the cluster VPC and region.
resource "google_compute_router" "cluster" {
  project = var.project_id
  name    = "${var.name}-router"
  region  = var.region
  network = google_compute_network.cluster.id
}

# Allow private workers to pull images from external registries.
resource "google_compute_router_nat" "outbound" {
  project                = var.project_id
  name                   = "${var.name}-nat"
  region                 = var.region
  router                 = google_compute_router.cluster.name
  nat_ip_allocate_option = "AUTO_ONLY"

  # Exclude unrelated subnets if more are added to the VPC.
  source_subnetwork_ip_ranges_to_nat = "LIST_OF_SUBNETWORKS"

  subnetwork {
    name                    = google_compute_subnetwork.cluster.self_link
    source_ip_ranges_to_nat = ["ALL_IP_RANGES"]
  }
}
