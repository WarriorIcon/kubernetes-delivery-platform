# Every run uses synthetic inputs and mocked providers. No credentials or backend.
mock_provider "google" {}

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
