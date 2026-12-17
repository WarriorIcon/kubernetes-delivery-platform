output "cluster_name" {
  description = "Use with gcloud container clusters get-credentials --dns-endpoint."
  value       = module.gke.cluster_name
}

output "location" {
  description = "Autopilot region or Standard zone for get-credentials --location."
  value       = module.gke.location
}

output "mode" {
  description = "GKE operating mode, autopilot or standard."
  value       = module.gke.mode
}
