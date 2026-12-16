locals {
  name   = "kdp-dev-hello"
  region = "us-central1"

  # Google hello-app releases 1.0 and 2.0 report their versions in HTTP responses.
  stable_image    = "us-docker.pkg.dev/google-samples/containers/gke/hello-app@sha256:649188051906c9df7f87fb2ef04a21acbdb009c0877fa67b3132b83230411f6e"
  candidate_image = "us-docker.pkg.dev/google-samples/containers/gke/hello-app@sha256:9b987009d04eb8f9ad3cc525a8e668ce985ce83fec015180a0619396127993fa"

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
  name       = local.name
  region     = local.region
  account_id = "kdp-dev-run"

  # Rollback moves traffic to A without creating another revision from the old image.
  image  = var.phase == "stable" ? local.stable_image : local.candidate_image
  routes = local.routes

  # This dev service is disposable. The reusable module defaults to protection.
  deletion_protection = false

  depends_on = [google_project_service.run]
}
