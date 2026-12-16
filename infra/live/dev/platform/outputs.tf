output "context" {
  description = "Expected kubeconfig context for explicit kubectl commands."
  value       = local.context
}

output "runtime_accounts" {
  description = "Service account to select in each workload's pod template."
  value       = { for name, baseline in module.baseline : name => baseline.service_account }
}
