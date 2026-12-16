output "cluster_name" {
  description = "Name for get-credentials after the worker pool is ready."
  value       = google_container_cluster.this.name
  depends_on  = [google_container_node_pool.workers]
}

output "location" {
  description = "Zone of the control plane and worker pool."
  value       = google_container_cluster.this.location
}
