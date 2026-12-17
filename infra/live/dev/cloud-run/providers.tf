provider "google" {
  project = var.project_id
  region  = var.region

  default_labels = {
    application = "kubernetes-delivery-platform"
    environment = "dev"
    managed_by  = "terraform"
  }
}
