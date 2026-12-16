locals {
  # Select the expected cluster even if the current kubectl context changes.
  context = "gke_${var.project_id}_${var.zone}_kdp-dev"
}

provider "kubernetes" {
  config_path    = var.kubeconfig_path
  config_context = local.context
}
