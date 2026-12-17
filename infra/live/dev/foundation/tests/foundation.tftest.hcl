mock_provider "google" {
  mock_resource "google_service_account" {
    override_during = plan
    defaults = {
      email  = "kdp-dev-gke-nodes@example-kdp-dev.iam.gserviceaccount.com"
      member = "serviceAccount:kdp-dev-gke-nodes@example-kdp-dev.iam.gserviceaccount.com"
    }
  }
}

variables {
  project_id = "example-kdp-dev"
}

run "prepare_gke" {
  command = plan

  assert {
    condition = (
      toset([for api in google_project_service.foundation : api.service]) == toset([
        "cloudresourcemanager.googleapis.com",
        "compute.googleapis.com",
        "container.googleapis.com",
        "dns.googleapis.com",
        "iamcredentials.googleapis.com",
        "logging.googleapis.com",
        "monitoring.googleapis.com",
        "sts.googleapis.com",
      ]) &&
      alltrue([for api in google_project_service.foundation : api.project == var.project_id && !api.disable_on_destroy])
    )
    error_message = "Enable only the dev foundation APIs and keep them available across rebuilds."
  }

  assert {
    condition = (
      google_service_account.gke_nodes.project == var.project_id &&
      google_service_account.gke_nodes.account_id == "kdp-dev-gke-nodes" &&
      output.node_service_account == "kdp-dev-gke-nodes@${var.project_id}.iam.gserviceaccount.com"
    )
    error_message = "The cluster must receive the dedicated dev node account email."
  }

  assert {
    condition = (
      google_project_iam_member.gke_nodes.project == var.project_id &&
      google_project_iam_member.gke_nodes.role == "roles/container.defaultNodeServiceAccount" &&
      google_project_iam_member.gke_nodes.member == "serviceAccount:${output.node_service_account}"
    )
    error_message = "Grant the minimum GKE node role to the dedicated account in dev."
  }
}

run "reject_display_name" {
  command = plan
  variables {
    project_id = "Kubernetes Delivery - Dev"
  }
  expect_failures = [var.project_id]
}
