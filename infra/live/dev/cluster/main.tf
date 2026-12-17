locals {
  name      = "kdp-dev"
  autopilot = var.mode == "autopilot"
  region    = local.autopilot ? var.region : substr(var.zone, 0, length(var.zone) - 2)
}

# Keep the VPC and outbound gateway on the cluster's teardown schedule.
module "network" {
  source     = "../../../modules/network"
  project_id = var.project_id
  name       = local.name
  region     = local.region
}

# Both modes use the same network and the foundation's worker identity.
module "gke" {
  source               = "../../../modules/gke-cluster"
  project_id           = var.project_id
  name                 = local.name
  mode                 = var.mode
  location             = local.autopilot ? local.region : var.zone
  network              = module.network.gke
  node_service_account = var.node_service_account

  worker_pool = local.autopilot ? null : {
    node_count   = var.node_count
    machine_type = var.machine_type
  }

  # This root is retired between dev sessions. The bootstrap root stays protected.
  deletion_protection = false
}
