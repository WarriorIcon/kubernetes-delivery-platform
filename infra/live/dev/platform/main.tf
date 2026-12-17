locals {
  # Allow three API pods, surge, draining pods and the probe, including GKE request adjustments.
  app = {
    lab-dev = {
      pods        = 8
      cpu         = "2"
      memory      = "4Gi"
      storage_gib = 0
    }
  }
  database = {
    lab-dev-db = {
      pods        = 3
      cpu         = "1"
      memory      = "2Gi"
      storage_gib = 10
    }
  }
  quotas = merge(local.app, var.enable_database_namespace ? local.database : {})
}

# Only workloads that need a database receive a separate data namespace.
module "baseline" {
  source   = "../../../modules/kube-baseline"
  for_each = local.quotas

  namespace = each.key
  quota     = each.value
}
