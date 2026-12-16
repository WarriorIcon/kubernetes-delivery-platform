output "project_id" {
  description = "Project ID after its required APIs are enabled."
  value       = google_project.this.project_id
  depends_on  = [google_project_service.required]
}

output "number" {
  description = "Google-assigned project number after API activation."
  value       = google_project.this.number
  depends_on  = [google_project_service.required]
}
