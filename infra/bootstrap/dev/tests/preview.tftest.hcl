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

run "bootstrap" {
  command = plan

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
