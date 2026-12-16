output "service_account" {
  description = "Name of the namespace-local workload identity."
  value       = kubernetes_service_account_v1.runtime.metadata[0].name
}
