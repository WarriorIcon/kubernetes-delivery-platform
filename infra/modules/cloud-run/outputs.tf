output "name" {
  description = "Service name for authenticated invocation."
  value       = google_cloud_run_v2_service.this.name
}

output "region" {
  description = "Location of the Cloud Run service."
  value       = google_cloud_run_v2_service.this.location
}

output "uri" {
  description = "Service URI. Authorization is required."
  value       = google_cloud_run_v2_service.this.uri
}

output "latest_ready_revision" {
  description = "Short name of the latest ready revision."
  value       = basename(google_cloud_run_v2_service.this.latest_ready_revision)
}

output "latest_created_revision" {
  description = "Short name of the latest created revision, even when it receives zero traffic."
  value       = basename(google_cloud_run_v2_service.this.latest_created_revision)
}

output "traffic" {
  description = "Requested percentages by revision, with LATEST for the initial route."
  value = {
    for target in google_cloud_run_v2_service.this.traffic :
    (target.type == "TRAFFIC_TARGET_ALLOCATION_TYPE_LATEST" ? "LATEST" : target.revision) => target.percent
  }
}

output "image" {
  description = "Image in the current revision template, independent of traffic routing."
  value       = google_cloud_run_v2_service.this.template[0].containers[0].image
}
