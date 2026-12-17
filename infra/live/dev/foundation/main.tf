# Enable the APIs that support the cluster, worker identity and telemetry.
resource "google_project_service" "foundation" {
  for_each = toset([
    "cloudresourcemanager.googleapis.com",
    "compute.googleapis.com",
    "container.googleapis.com",
    "dns.googleapis.com",
    "iamcredentials.googleapis.com",
    "logging.googleapis.com",
    "monitoring.googleapis.com",
    "sts.googleapis.com",
  ])

  project = var.project_id
  service = each.value

  # Leave the API enabled if Terraform stops managing its registration.
  disable_on_destroy = false
}
