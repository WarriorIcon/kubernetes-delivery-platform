# Keep namespace lifetime and the workload identities tied to this cluster.
module "baseline" {
  source   = "../../../modules/kube-baseline"
  for_each = toset(var.enable_database_namespace ? ["app-dev", "data-dev"] : ["app-dev"])

  namespace = each.key
}
