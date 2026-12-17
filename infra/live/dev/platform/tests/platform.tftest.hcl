mock_provider "kubernetes" {}

variables {
  project_id      = "example-dev-000001"
  location        = "us-central1"
  cluster_server  = "https://gke-example.us-central1.gke.goog"
  kubeconfig_path = "/example/private/kubeconfig"
}

run "stateless_platform" {
  command = plan

  assert {
    condition     = toset(keys(output.runtime_accounts)) == toset(["app-dev"])
    error_message = "A stateless release requires only the application namespace."
  }
}

run "two_dev_namespaces" {
  command = plan

  variables {
    enable_database_namespace = true
  }

  assert {
    condition     = output.context == "gke_example-dev-000001_us-central1_kdp-dev"
    error_message = "The provider must target the expected dev cluster."
  }

  assert {
    condition = (
      toset(keys(output.runtime_accounts)) == toset(["app-dev", "data-dev"]) &&
      alltrue([for name in values(output.runtime_accounts) : name == "runtime"])
    )
    error_message = "Separate the application and database identities."
  }
}

run "alternate_dev_zone" {
  command = plan
  variables {
    location       = "us-west1-b"
    cluster_server = "https://gke-example.us-west1-b.gke.goog"
  }
  assert {
    condition     = output.context == "gke_example-dev-000001_us-west1-b_kdp-dev"
    error_message = "The named context must follow the configured cluster zone."
  }
}

run "reject_ambiguous_location" {
  command = plan
  variables {
    location = "us-central1/a"
  }
  expect_failures = [var.location]
}

run "reject_insecure_endpoint" {
  command = plan
  variables {
    cluster_server = "http://gke-example.us-central1.gke.goog"
  }
  expect_failures = [var.cluster_server]
}

run "reject_non_gke_endpoint" {
  command = plan
  variables {
    cluster_server = "https://gke-example.us-central1.gke.goog.example.org"
  }
  expect_failures = [var.cluster_server]
}

run "reject_relative_kubeconfig" {
  command = plan
  variables {
    kubeconfig_path = "./kubeconfig"
  }
  expect_failures = [var.kubeconfig_path]
}

run "workload_guardrails" {
  command = plan
  module {
    source = "../../../modules/kube-baseline"
  }

  variables {
    namespace = "example-workload"
  }

  assert {
    condition = (
      kubernetes_namespace_v1.workload.metadata[0].labels["pod-security.kubernetes.io/enforce"] == "restricted" &&
      kubernetes_service_account_v1.runtime.metadata[0].namespace == var.namespace &&
      !kubernetes_default_service_account_v1.default.automount_service_account_token &&
      !kubernetes_service_account_v1.runtime.automount_service_account_token
    )
    error_message = "Enforce restricted Pod Security and keep the runtime token unmounted."
  }
}
