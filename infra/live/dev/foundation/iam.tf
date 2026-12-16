# An additive grant preserves unrelated members of the same project role.
resource "google_project_iam_member" "gke_nodes" {
  project = var.project_id
  role    = "roles/container.defaultNodeServiceAccount"
  member  = google_service_account.gke_nodes.member

  depends_on = [
    google_project_service.foundation["cloudresourcemanager.googleapis.com"],
    google_project_service.foundation["container.googleapis.com"],
  ]
}
