# Bound resource requests and storage across the namespace.
resource "kubernetes_resource_quota_v1" "workload" {
  metadata {
    name      = "workload"
    namespace = kubernetes_namespace_v1.workload.metadata[0].name
  }

  spec {
    hard = {
      pods                   = tostring(var.quota.pods)
      "requests.cpu"         = var.quota.cpu
      "requests.memory"      = var.quota.memory
      "requests.storage"     = var.quota.storage_gib == 0 ? "0" : "${var.quota.storage_gib}Gi"
      persistentvolumeclaims = var.quota.storage_gib == 0 ? "0" : "1"

      # Keep workload Services internal to the cluster.
      "services.loadbalancers" = "0"
      "services.nodeports"     = "0"
    }
  }
}
