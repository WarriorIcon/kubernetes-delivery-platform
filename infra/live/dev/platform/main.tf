locals {
  # Allow three API pods, surge, draining pods and the probe, including GKE request adjustments.
  quotas = {
    lab-dev = {
      pods        = 8
      cpu         = "2"
      memory      = "4Gi"
      storage_gib = 0
    }
    lab-dev-db = {
      pods        = 3
      cpu         = "1"
      memory      = "2Gi"
      storage_gib = 10
    }
  }
}

# Give the API and database their own namespace, quota and runtime identity.
module "baseline" {
  source   = "../../../modules/kube-baseline"
  for_each = local.quotas

  namespace = each.key
  quota     = each.value
}
