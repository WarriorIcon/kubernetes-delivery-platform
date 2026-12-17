mock_provider "kubernetes" {}

variables {
  project_id      = "example-dev-000001"
  location        = "us-central1"
  cluster_server  = "https://gke-example.us-central1.gke.goog"
  kubeconfig_path = "/example/private/kubeconfig"
}

run "two_dev_namespaces" {
  command = plan

  assert {
    condition     = output.context == "gke_example-dev-000001_us-central1_kdp-dev"
    error_message = "The provider must target the expected dev cluster."
  }

  assert {
    condition = (
      toset(keys(output.runtime_accounts)) == toset(["lab-dev", "lab-dev-db"]) &&
      alltrue([for name in values(output.runtime_accounts) : name == "runtime"]) &&
      local.quotas["lab-dev"].pods == 8 &&
      local.quotas["lab-dev"].cpu == "2" && local.quotas["lab-dev"].memory == "4Gi" &&
      local.quotas["lab-dev"].storage_gib == 0 &&
      local.quotas["lab-dev-db"].storage_gib == 10
    )
    error_message = "Separate the API and database. Reserve storage only for the database."
  }

  assert {
    condition = toset([
      for policy in kubernetes_network_policy_v1.allow : join("/", [
        one(one(policy.spec[0].ingress).from).namespace_selector[0].match_labels["kubernetes.io/metadata.name"],
        one(one(policy.spec[0].ingress).from).pod_selector[0].match_labels["app.kubernetes.io/name"],
        policy.metadata[0].namespace,
        policy.spec[0].pod_selector[0].match_labels["app.kubernetes.io/name"],
        one(one(policy.spec[0].ingress).ports).protocol,
        one(one(policy.spec[0].ingress).ports).port,
      ])
      ]) == toset([
      "lab-dev/probe/lab-dev/url-shortener/TCP/8080",
      "lab-dev/http-client/lab-dev/http-service/TCP/http",
      "lab-dev/url-shortener/lab-dev-db/postgres/TCP/5432",
      "lab-dev-db/migrate/lab-dev-db/postgres/TCP/5432",
    ])
    error_message = "Only approved clients may reach either API. Only the shortener and migration job may reach PostgreSQL."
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
    quota = {
      pods        = 3
      cpu         = "1"
      memory      = "2Gi"
      storage_gib = 10
    }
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

  assert {
    condition = (
      kubernetes_network_policy_v1.deny_ingress.metadata[0].namespace == var.namespace &&
      toset(kubernetes_network_policy_v1.deny_ingress.spec[0].policy_types) == toset(["Ingress"]) &&
      length(kubernetes_network_policy_v1.deny_ingress.spec[0].ingress) == 0 &&
      length(coalesce(kubernetes_network_policy_v1.deny_ingress.spec[0].pod_selector[0].match_labels, {})) == 0 &&
      length(kubernetes_network_policy_v1.deny_ingress.spec[0].pod_selector[0].match_expressions) == 0
    )
    error_message = "Block ingress by default for every pod in the namespace."
  }

  assert {
    condition = (
      kubernetes_resource_quota_v1.workload.metadata[0].namespace == var.namespace &&
      kubernetes_resource_quota_v1.workload.spec[0].hard["services.loadbalancers"] == "0" &&
      kubernetes_resource_quota_v1.workload.spec[0].hard["services.nodeports"] == "0" &&
      kubernetes_resource_quota_v1.workload.spec[0].hard["pods"] == "3" &&
      kubernetes_resource_quota_v1.workload.spec[0].hard["requests.cpu"] == "1" &&
      kubernetes_resource_quota_v1.workload.spec[0].hard["requests.memory"] == "2Gi" &&
      kubernetes_resource_quota_v1.workload.spec[0].hard["persistentvolumeclaims"] == "1" &&
      kubernetes_resource_quota_v1.workload.spec[0].hard["requests.storage"] == "10Gi"
    )
    error_message = "Keep external services disabled and storage limited to one bounded claim."
  }

  assert {
    condition = (
      kubernetes_role_v1.observer.metadata[0].namespace == var.namespace &&
      alltrue([for rule in kubernetes_role_v1.observer.rule :
        toset(rule.verbs) == toset(["get", "list", "watch"]) &&
        length(setintersection(rule.resources, toset(["*", "secrets", "pods/log", "pods/exec"]))) == 0
      ])
    )
    error_message = "Observer access must remain read-only and exclude privileged data and subresources."
  }
}
