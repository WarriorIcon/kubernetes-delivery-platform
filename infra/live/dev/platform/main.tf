locals {
  # Leave room for an API rollout and a client, plus the database and schema job.
  quotas = {
    lab-dev = {
      pods        = 6
      cpu         = "1"
      memory      = "1Gi"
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
