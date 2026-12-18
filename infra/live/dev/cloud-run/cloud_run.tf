locals {
  # Stage creates revision B with all traffic still pinned to A.
  candidate_percent = lookup({ canary = 10, half = 50, promote = 100 }, var.phase, 0)
  routes = var.phase == "stable" ? [] : [
    for route in [
      { revision = var.stable_revision, percent = 100 - local.candidate_percent },
      { revision = var.candidate_revision, percent = local.candidate_percent }
    ] : route if route.percent > 0
  ]
}

# Enable this target independently of the GKE foundation.
resource "google_project_service" "run" {
  project = var.project_id
  service = "run.googleapis.com"

  # Leave the API available for other services when retiring this deployment.
  disable_on_destroy = false
}

module "service" {
  source = "../../../modules/cloud-run"

  project_id = var.project_id
  name       = var.service_name
  region     = var.region
  account_id = var.account_id

  # Rollback moves traffic to A without creating another revision from the old image.
  image  = var.phase == "stable" ? var.stable_image : var.candidate_image
  routes = local.routes

  # This dev service is disposable. The reusable module defaults to protection.
  deletion_protection = false

  depends_on = [google_project_service.run]
}
