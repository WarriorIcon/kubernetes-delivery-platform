# Give GKE nodes a dedicated identity for system tasks.
resource "google_service_account" "gke_nodes" {
  project      = var.project_id
  account_id   = "kdp-dev-gke-nodes"
  display_name = "Kubernetes Delivery - Dev GKE nodes"
  description  = "Node identity for the dev cluster. Workloads use separate Kubernetes service accounts."
}
