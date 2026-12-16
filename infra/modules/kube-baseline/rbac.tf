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

# Define read-only inspection rights and leave binding them to the operator.
resource "kubernetes_role_v1" "observer" {
  metadata {
    name      = "workload-observer"
    namespace = kubernetes_namespace_v1.workload.metadata[0].name
  }

  rule {
    api_groups = [""]
    resources  = ["pods", "services", "persistentvolumeclaims", "resourcequotas"]
    verbs      = ["get", "list", "watch"]
  }

  rule {
    api_groups = ["apps"]
    resources  = ["deployments", "replicasets", "statefulsets"]
    verbs      = ["get", "list", "watch"]
  }

  rule {
    api_groups = ["batch"]
    resources  = ["jobs"]
    verbs      = ["get", "list", "watch"]
  }
}
