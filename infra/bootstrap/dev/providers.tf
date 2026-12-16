locals {
  labels = {
    application = "kubernetes-delivery-platform"
    environment = "dev"
    managed_by  = "terraform"
  }
}

# The dev project does not exist when the first request is made.
provider "google" {
  default_labels = local.labels
}

# Charge Budget API quota to the newly created project.
provider "google" {
  alias           = "budgets"
  billing_project = var.project_id
  # User credentials require an explicit quota project for the Budget API.
  user_project_override = true
}
