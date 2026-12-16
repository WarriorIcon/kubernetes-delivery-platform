variable "project_id" {
  description = "Project created by the dev bootstrap."
  type        = string
  nullable    = false

  validation {
    condition     = can(regex("^[a-z][a-z0-9-]{4,28}[a-z0-9]$", var.project_id))
    error_message = "Use the project ID from the bootstrap output."
  }
}

variable "node_service_account" {
  description = "Full email of the dedicated worker identity from the foundation output."
  type        = string
  nullable    = false

  validation {
    condition     = var.node_service_account == "kdp-dev-gke-nodes@${var.project_id}.iam.gserviceaccount.com"
    error_message = "Use the dev node identity supplied by the foundation root."
  }
}

variable "zone" {
  description = "Single zone for the control plane and worker pool."
  type        = string
  default     = "us-central1-a"
  nullable    = false

  validation {
    condition     = can(regex("^[a-z]+-[a-z]+[0-9]+-[a-z]$", var.zone))
    error_message = "Supply a single GCP zone such as us-central1-a."
  }
}

variable "node_count" {
  description = "Worker count before upgrades. Reserve quota for one surge worker."
  type        = number
  default     = 2
  nullable    = false

  validation {
    condition     = contains([1, 2, 3], var.node_count)
    error_message = "Dev permits one to three workers."
  }
}

variable "machine_type" {
  description = "E2 worker size for the short-lived dev environment."
  type        = string
  default     = "e2-standard-2"
  nullable    = false

  validation {
    condition     = contains(["e2-medium", "e2-standard-2", "e2-standard-4"], var.machine_type)
    error_message = "Choose e2-medium, e2-standard-2 or e2-standard-4 after checking workload and quota requirements."
  }

  # Use the documented network policy minimum for shared-core workers.
  validation {
    condition     = var.machine_type != "e2-medium" || var.node_count == 3
    error_message = "Use three e2-medium workers for network policy or choose an e2-standard size."
  }
}
