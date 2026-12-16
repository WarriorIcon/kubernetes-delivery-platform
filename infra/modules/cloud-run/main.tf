# Keep the image template independent of routing so traffic changes reuse existing revisions.
resource "google_cloud_run_v2_service" "this" {
  project  = var.project_id
  name     = var.name
  location = var.region

  deletion_protection = var.deletion_protection

  # Allow requests from the operator's authenticated local proxy.
  ingress = "INGRESS_TRAFFIC_ALL"
  # Enforce the Cloud Run Invoker IAM check on every request.
  invoker_iam_disabled = false

  # Divide the instance limit across revisions receiving traffic.
  scaling {
    min_instance_count = 0
    max_instance_count = 2
  }

  template {
    service_account = google_service_account.runtime.email

    containers {
      image = var.image
      ports {
        container_port = 8080
      }

      resources {
        # Allocate CPU while the instance is processing requests.
        cpu_idle = true
        limits = {
          cpu    = "1"
          memory = "256Mi"
        }
      }
    }
  }

  # Let Cloud Run assign the first revision name. Pin all later targets explicitly.
  dynamic "traffic" {
    for_each = length(var.routes) == 0 ? [{ revision = null, percent = 100 }] : var.routes
    content {
      type     = traffic.value.revision == null ? "TRAFFIC_TARGET_ALLOCATION_TYPE_LATEST" : "TRAFFIC_TARGET_ALLOCATION_TYPE_REVISION"
      revision = traffic.value.revision
      percent  = traffic.value.percent
    }
  }
}
