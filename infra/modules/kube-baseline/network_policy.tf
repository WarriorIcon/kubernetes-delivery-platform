# Deny ingress to every pod until the caller defines explicit allow rules.
resource "kubernetes_network_policy_v1" "deny_ingress" {
  metadata {
    name      = "default-deny-ingress"
    namespace = kubernetes_namespace_v1.workload.metadata[0].name
  }

  spec {
    pod_selector {}
    policy_types = ["Ingress"]
  }
}
