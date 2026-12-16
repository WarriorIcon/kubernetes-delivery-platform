output "node_service_account" {
  description = "Email of the dedicated GKE node identity for the cluster root."
  value       = google_service_account.gke_nodes.email
}
