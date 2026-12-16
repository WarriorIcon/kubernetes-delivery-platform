locals {
  name   = "kdp-dev"
  region = substr(var.zone, 0, length(var.zone) - 2)
}

# Keep the VPC and outbound gateway on the cluster's teardown schedule.
module "network" {
  source     = "../../../modules/network"
  project_id = var.project_id
  name       = local.name
  region     = local.region
}

# Attach one zonal cluster to the VPC and the foundation's worker identity.
module "gke" {
  source               = "../../../modules/gke-cluster"
  project_id           = var.project_id
  name                 = local.name
  zone                 = var.zone
  network              = module.network.gke
  node_service_account = var.node_service_account
  node_count           = var.node_count
  machine_type         = var.machine_type

  # This root is retired between dev sessions. The bootstrap root stays protected.
  deletion_protection = false
}
