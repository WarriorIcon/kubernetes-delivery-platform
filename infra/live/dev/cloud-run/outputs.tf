output "service_name" {
  description = "Service name for gcloud run services proxy."
  value       = module.service.name
}

output "region" {
  description = "Cloud Run service region."
  value       = module.service.region
}

output "uri" {
  description = "Service URL for authenticated HTTP requests."
  value       = module.service.uri
}

output "latest_ready_revision" {
  description = "Save this name as stable_revision immediately after the stable apply."
  value       = module.service.latest_ready_revision
}

output "latest_created_revision" {
  description = "Save this name as candidate_revision after stage and verify readiness."
  value       = module.service.latest_created_revision
}

output "traffic" {
  description = "Requested traffic allocation. Check the reconciled service before advancing."
  value       = module.service.traffic
}
