locals {
  # Both deployment paths need IAM to create their own service accounts.
  shared_services = toset([
    "billingbudgets.googleapis.com",
    "iam.googleapis.com",
    "storage.googleapis.com",
  ])
}

# Create the project and register the shared APIs once.
module "project" {
  source = "../../modules/project"

  project_id      = var.project_id
  project_name    = var.project_name
  billing_account = var.billing_account_id
  labels          = local.labels
  services        = local.shared_services
}
