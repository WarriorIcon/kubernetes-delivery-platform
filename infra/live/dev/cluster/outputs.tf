output "cluster_name" {
  description = "Use with gcloud container clusters get-credentials --dns-endpoint."
  value       = module.gke.cluster_name
}

output "location" {
  description = "Zonal location to pass to get-credentials."
  value       = module.gke.location
}
