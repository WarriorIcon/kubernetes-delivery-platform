# Enable each API requested by the caller.
resource "google_project_service" "required" {
  for_each = var.services

  project = google_project.this.project_id
  service = each.key

  # Leave the API enabled if Terraform stops managing its registration.
  disable_on_destroy = false
}
