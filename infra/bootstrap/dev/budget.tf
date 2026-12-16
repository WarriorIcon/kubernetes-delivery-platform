# Alert the default billing contacts as monthly dev spending reaches each threshold.
resource "google_billing_budget" "dev" {
  provider = google.budgets

  billing_account = var.billing_account_id
  display_name    = "${var.project_name} monthly spend"

  budget_filter {
    # Scope alerts to this project's numeric identifier.
    projects        = ["projects/${module.project.number}"]
    calendar_period = "MONTH"
  }

  amount {
    specified_amount {
      currency_code = var.budget_currency
      units         = tostring(var.monthly_budget)
    }
  }

  dynamic "threshold_rules" {
    for_each = [0.5, 0.9, 1.0]
    content {
      threshold_percent = threshold_rules.value
      spend_basis       = "CURRENT_SPEND"
    }
  }
}
