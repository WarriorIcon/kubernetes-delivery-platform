# Give the container an identity separate from the principal deploying it.
resource "google_service_account" "runtime" {
  project      = var.project_id
  account_id   = var.account_id
  display_name = "Cloud Run runtime for ${var.name}"
  description  = "Dedicated workload identity for ${var.name}. No project roles are granted by this module."
}
