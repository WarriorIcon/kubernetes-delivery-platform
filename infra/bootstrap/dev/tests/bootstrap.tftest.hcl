# Every run uses synthetic inputs and mocked providers. No credentials or backend.
mock_provider "google" {
  mock_resource "google_project" {
    override_during = plan
    defaults = {
      number = "123456789012"
    }
  }
}

mock_provider "google" {
  alias = "budgets"
}

variables {
  project_id         = "example-dev-000001"
  billing_account_id = "ABCDEF-000000-111111"
  budget_currency    = "USD"
  monthly_budget     = 10
}

run "standalone_project" {
  command = plan

  module {
    source = "../../modules/project"
  }

  variables {
    project_name    = "Kubernetes Delivery - Dev"
    billing_account = "ABCDEF-000000-111111"
    labels          = { environment = "dev" }
    services        = ["storage.googleapis.com", "billingbudgets.googleapis.com", "iam.googleapis.com"]
  }

  assert {
    condition = (
      google_project.this.project_id == var.project_id &&
      google_project.this.name == var.project_name &&
      google_project.this.billing_account == var.billing_account &&
      google_project.this.deletion_policy == "PREVENT" &&
      !google_project.this.auto_create_network &&
      google_project.this.labels["environment"] == "dev"
    )
    error_message = "The new dev project needs billing, deletion protection and no default VPC."
  }

  assert {
    condition = (
      toset(keys(google_project_service.required)) == var.services &&
      alltrue([for api in google_project_service.required : api.project == var.project_id && !api.disable_on_destroy])
    )
    error_message = "The module must register exactly the requested APIs and leave them enabled on removal."
  }
}

run "bootstrap" {
  command = plan

  assert {
    condition = output.gke == {
      zone         = "us-central1-a"
      machine_type = "e2-standard-2"
      node_count   = 2
    }
    error_message = "Omitting gke must preserve the cluster defaults and expose only worker placement and size."
  }

  assert {
    condition = local.labels == {
      application = "kubernetes-delivery-platform"
      environment = "dev"
      managed_by  = "terraform"
      } && local.shared_services == toset([
        "billingbudgets.googleapis.com", "iam.googleapis.com", "storage.googleapis.com"
    ])
    error_message = "Bootstrap must supply the common labels and APIs needed by both paths."
  }

  assert {
    condition = (
      google_storage_bucket.state.name == "tfstate-dev-${substr(sha256("123456789012"), 0, 24)}" &&
      google_storage_bucket.state.project == var.project_id &&
      google_storage_bucket.state.location == "US-CENTRAL1" &&
      google_storage_bucket.state.uniform_bucket_level_access &&
      google_storage_bucket.state.public_access_prevention == "enforced" &&
      google_storage_bucket.state.versioning[0].enabled &&
      google_storage_bucket.state.deletion_policy == "PREVENT" &&
      !google_storage_bucket.state.force_destroy
    )
    error_message = "The state bucket must stay private, versioned and protected."
  }

  assert {
    condition = (
      length(google_storage_bucket.state.lifecycle_rule) == 1 &&
      alltrue([for rule in google_storage_bucket.state.lifecycle_rule :
        one(rule.action).type == "Delete" &&
        one(rule.condition).with_state == "ARCHIVED" &&
        one(rule.condition).days_since_noncurrent_time == 30 &&
        one(rule.condition).num_newer_versions == 5
      ])
    )
    error_message = "Cleanup must only remove older archived versions with five newer versions."
  }

  assert {
    condition = (
      google_billing_budget.dev.billing_account == var.billing_account_id &&
      google_billing_budget.dev.display_name == "Kubernetes Delivery - Dev monthly spend" &&
      toset(google_billing_budget.dev.budget_filter[0].projects) == toset(["projects/123456789012"]) &&
      google_billing_budget.dev.budget_filter[0].calendar_period == "MONTH" &&
      google_billing_budget.dev.amount[0].specified_amount[0].currency_code == var.budget_currency &&
      tonumber(google_billing_budget.dev.amount[0].specified_amount[0].units) == var.monthly_budget &&
      toset([for threshold in google_billing_budget.dev.threshold_rules : threshold.threshold_percent]) == toset([0.5, 0.9, 1]) &&
      alltrue([for threshold in google_billing_budget.dev.threshold_rules : threshold.spend_basis == "CURRENT_SPEND"])
    )
    error_message = "The budget must use only the dev project number, requested amount and three actual-spend alerts."
  }
}

run "gke_zone_only" {
  command = plan
  variables {
    gke = { zone = "us-central1-b" }
  }

  assert {
    condition = output.gke == {
      zone         = "us-central1-b"
      machine_type = "e2-standard-2"
      node_count   = 2
    }
    error_message = "A private zone override must retain the default worker size and count."
  }
}

run "custom_gke_workers" {
  command = plan
  variables {
    gke = {
      zone         = "us-east1-b"
      machine_type = "e2-medium"
      node_count   = 3
    }
  }

  assert {
    condition     = output.gke == var.gke && google_storage_bucket.state.location == "US-CENTRAL1"
    error_message = "Changing GKE placement must preserve the state bucket location."
  }
}

run "reject_gke_region" {
  command = plan
  variables {
    gke = { zone = "us-central1" }
  }
  expect_failures = [var.gke]
}

run "reject_unsupported_gke_machine_type" {
  command = plan
  variables {
    gke = { machine_type = "e2-standard-8" }
  }
  expect_failures = [var.gke]
}

run "reject_oversized_gke_pool" {
  command = plan
  variables {
    gke = { node_count = 4 }
  }
  expect_failures = [var.gke]
}

run "reject_undersized_gke_shared_core_pool" {
  command = plan
  variables {
    gke = { machine_type = "e2-medium" }
  }
  expect_failures = [var.gke]
}

run "reject_bad_project_id" {
  command = plan
  variables {
    project_id = "Bad_ID"
  }
  expect_failures = [var.project_id]
}

run "reject_bad_billing_id" {
  command = plan
  variables {
    billing_account_id = "billingAccounts/example"
  }
  expect_failures = [var.billing_account_id]
}

run "reject_bad_currency" {
  command = plan
  variables {
    budget_currency = "usd"
  }
  expect_failures = [var.budget_currency]
}

run "reject_zero_budget" {
  command = plan
  variables {
    monthly_budget = 0
  }
  expect_failures = [var.monthly_budget]
}

run "reject_fractional_budget" {
  command = plan
  variables {
    monthly_budget = 0.5
  }
  expect_failures = [var.monthly_budget]
}

run "reject_long_display_name" {
  command = plan
  variables {
    project_name = "Kubernetes Delivery Platform - Dev"
  }
  expect_failures = [var.project_name]
}

run "reject_example_ids" {
  command = plan
  variables {
    project_id         = "example-k8s-delivery-dev"
    billing_account_id = "000000-000000-000000"
  }
  expect_failures = [var.project_id, var.billing_account_id]
}

run "reject_long_project_id" {
  command = plan
  variables {
    project_id = "kubernetes-delivery-platform-dev"
  }
  expect_failures = [var.project_id]
}
