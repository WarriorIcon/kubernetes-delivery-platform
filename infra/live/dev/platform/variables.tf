variable "project_id" {
  description = "Project ID of the dev GKE cluster."
  type        = string
  nullable    = false

  validation {
    condition     = can(regex("^[a-z][a-z0-9-]{4,28}[a-z0-9]$", var.project_id))
    error_message = "Provide the project ID from the dev bootstrap."
  }
}

variable "zone" {
  description = "Zone of the dev GKE cluster."
  type        = string
  default     = "us-central1-a"
  nullable    = false

  validation {
    condition     = can(regex("^[a-z]+-[a-z]+[0-9]+-[a-z]$", var.zone))
    error_message = "Provide a Google Cloud zone such as us-central1-a."
  }
}

variable "kubeconfig_path" {
  description = "Absolute Linux path to a private kubeconfig generated for the dev cluster."
  type        = string
  nullable    = false

  validation {
    condition     = startswith(var.kubeconfig_path, "/") && !endswith(var.kubeconfig_path, "/")
    error_message = "Use the absolute file path in the operator's environment."
  }
}
