# Adopt the default account that Kubernetes creates with each namespace.
resource "kubernetes_default_service_account_v1" "default" {
  metadata {
    namespace = kubernetes_namespace_v1.workload.metadata[0].name
  }

  # Pods that omit serviceAccountName should start without an API token.
  automount_service_account_token = false
}

# Provide an explicit workload identity without a default token mount.
resource "kubernetes_service_account_v1" "runtime" {
  metadata {
    name      = "runtime"
    namespace = kubernetes_namespace_v1.workload.metadata[0].name
  }

  automount_service_account_token = false
}
