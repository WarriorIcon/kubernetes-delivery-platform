output "gke" {
  description = "VPC-native cluster network, available once the egress gateway is in place."
  value = {
    network_id         = google_compute_network.cluster.id
    subnetwork_id      = google_compute_subnetwork.cluster.id
    pods_range         = local.pods_range
    services_range     = local.services_range
    control_plane_cidr = cidrsubnet(var.address_space, 12, 32)
  }
  depends_on = [google_compute_router_nat.outbound]
}
