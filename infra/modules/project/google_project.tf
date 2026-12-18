# Create a standalone project and link it to the caller's billing account.
resource "google_project" "this" {
  project_id      = var.project_id
  name            = var.project_name
  billing_account = var.billing_account
  labels          = var.labels

  # Remove the generated default VPC so the caller can define its own network.
  auto_create_network = false
  # Keep the project protected even if Terraform drops this resource block.
  deletion_policy = "PREVENT"

  lifecycle {
    # Reject plans that would replace or destroy the project.
    prevent_destroy = true
  }
}
