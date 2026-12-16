variable "project_name" {
  description = "Human-readable display name in Google Cloud. Can be renamed."
  type        = string
  default     = "Kubernetes Delivery - Dev"
  nullable    = false

  validation {
    condition     = can(regex("^[A-Za-z0-9 '!\\-]{3,29}[A-Za-z0-9]$", var.project_name))
    error_message = "Use 4 to 30 letters, numbers, spaces, apostrophes, exclamation points or hyphens. End with a letter or digit."
  }
}

variable "project_id" {
  description = "Globally unique ID for a new, standalone development project."
  type        = string
  nullable    = false

  validation {
    condition = (can(regex("^[a-z][a-z0-9-]{4,28}[a-z0-9]$", var.project_id)) &&
      !can(regex("google|ssl", var.project_id)) && var.project_id != "example-k8s-delivery-dev"
    )
    error_message = "Use 6 to 30 lowercase letters, digits or hyphens, starting with a letter and ending with a letter or digit. Replace the sample ID and avoid reserved strings google and ssl."
  }
}

variable "billing_account_id" {
  description = "Active billing account ID without the billingAccounts/ prefix."
  type        = string
  sensitive   = true
  nullable    = false

  validation {
    condition     = can(regex("^[A-Z0-9]{6}-[A-Z0-9]{6}-[A-Z0-9]{6}$", var.billing_account_id)) && var.billing_account_id != "000000-000000-000000"
    error_message = "Use the billing account ID in XXXXXX-XXXXXX-XXXXXX format."
  }
}

variable "budget_currency" {
  description = "Three-letter ISO currency code of the billing account."
  type        = string
  nullable    = false

  validation {
    condition     = can(regex("^[A-Z]{3}$", var.budget_currency))
    error_message = "Provide the billing currency in three uppercase letters."
  }
}

variable "monthly_budget" {
  description = "Monthly spend alert threshold in whole units of the billing currency. Alerts do not stop charges."
  type        = number
  nullable    = false

  validation {
    condition     = var.monthly_budget > 0 && floor(var.monthly_budget) == var.monthly_budget
    error_message = "Choose a positive whole number of currency units."
  }
}

variable "gke" {
  description = "Optional placement and worker sizing for the separate dev cluster root."
  type = object({
    zone         = optional(string, "us-central1-a")
    machine_type = optional(string, "e2-standard-2")
    node_count   = optional(number, 2)
  })
  default  = {}
  nullable = false

  validation {
    condition     = can(regex("^[a-z]+-[a-z]+[0-9]+-[a-z]$", var.gke.zone))
    error_message = "Use a single GCP zone such as us-central1-a."
  }

  validation {
    condition     = contains(["e2-medium", "e2-standard-2", "e2-standard-4"], var.gke.machine_type)
    error_message = "Choose e2-medium, e2-standard-2 or e2-standard-4 for dev workers."
  }

  validation {
    condition     = contains([1, 2, 3], var.gke.node_count)
    error_message = "Dev permits one to three workers."
  }

  validation {
    condition     = var.gke.machine_type != "e2-medium" || var.gke.node_count == 3
    error_message = "Use three e2-medium workers for network policy or choose an e2-standard size."
  }
}
