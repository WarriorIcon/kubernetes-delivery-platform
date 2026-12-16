provider "google" {
  project = var.project_id
  region  = local.region

  default_labels = {
    application = "kubernetes-delivery-platform"
    environment = "dev"
    managed_by  = "terraform"
  }
}
