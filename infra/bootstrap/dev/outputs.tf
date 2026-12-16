output "project_id" {
  description = "Project selected by later dev roots."
  value       = module.project.project_id
}

output "state_bucket" {
  description = "Bucket name to supply to the GCS backend during migration."
  value       = google_storage_bucket.state.name
}

output "gke" {
  description = "Zone, machine type and worker count consumed by the dev cluster root."
  value       = var.gke
}
