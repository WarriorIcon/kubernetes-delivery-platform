locals {
  labels = {
    application = "kubernetes-delivery-platform"
    environment = "dev"
    managed_by  = "terraform"
  }
}

provider "google" {
  project        = var.project_id
  region         = local.region
  zone           = local.autopilot ? null : var.zone
  default_labels = local.labels
}
