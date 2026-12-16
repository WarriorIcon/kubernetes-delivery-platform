# Give this cluster a dedicated VPC.
resource "google_compute_network" "cluster" {
  project = var.project_id
  name    = "${var.name}-vpc"

  # Reserve subnet placement and CIDR selection for subnets.tf.
  auto_create_subnetworks = false
  routing_mode            = "REGIONAL"
}
