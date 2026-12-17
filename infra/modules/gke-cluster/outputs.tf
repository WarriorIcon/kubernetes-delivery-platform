output "cluster_name" {
  description = "Name for get-credentials after any Standard worker pool is ready."
  value       = google_container_cluster.this.name
  depends_on  = [google_container_node_pool.workers]
}

output "location" {
  description = "Autopilot region or Standard zone."
  value       = google_container_cluster.this.location
}

output "mode" {
  description = "GKE operating mode."
  value       = var.mode
}
