variable "project_id" {
  description = "Project ID of the dev GKE cluster."
  type        = string
  nullable    = false

  validation {
    condition     = can(regex("^[a-z][a-z0-9-]{4,28}[a-z0-9]$", var.project_id))
    error_message = "Provide the project ID from the dev bootstrap."
  }
}

variable "enable_database_namespace" {
  description = "Create a separate restricted namespace and storage quota for an in-cluster database."
  type        = bool
  default     = false
  nullable    = false
}

variable "location" {
  description = "Region or zone from the verified GKE cluster output."
  type        = string
  nullable    = false

  validation {
    condition     = can(regex("^[a-z]+-[a-z]+[0-9]+(-[a-z])?$", var.location))
    error_message = "Provide a Google Cloud region or zone, such as us-central1 or us-central1-a."
  }
}

variable "cluster_server" {
  description = "HTTPS DNS endpoint verified against the dev cluster by the platform preflight."
  type        = string
  nullable    = false

  validation {
    # Match the preflight's DNS limits of 253 characters per host and 63 per label.
    condition = (
      length(var.cluster_server) <= length("https://") + 253 &&
      can(regex("^https://([a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?[.])+gke[.]goog$", var.cluster_server))
    )
    error_message = "Use the verified HTTPS GKE DNS endpoint without a port, path or query."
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
