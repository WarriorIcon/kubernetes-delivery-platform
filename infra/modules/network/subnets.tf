locals {
  pods_range     = "${var.name}-pods"
  services_range = "${var.name}-services"
}

# Allocate separate node, pod and Service ranges from the same VPC address plan.
resource "google_compute_subnetwork" "cluster" {
  project       = var.project_id
  name          = "${var.name}-nodes"
  region        = var.region
  network       = google_compute_network.cluster.id
  ip_cidr_range = cidrsubnet(var.address_space, 8, 0)

  # Let workers without external addresses reach Google APIs.
  private_ip_google_access = true

  secondary_ip_range {
    range_name    = local.pods_range
    ip_cidr_range = cidrsubnet(var.address_space, 4, 1)
  }

  secondary_ip_range {
    range_name    = local.services_range
    ip_cidr_range = cidrsubnet(var.address_space, 8, 1)
  }
}
