variable "project_id" {
  description = "Project where foundation enabled the Kubernetes Engine API."
  type        = string
}

variable "mode" {
  description = "Use regional Autopilot or a zonal Standard cluster."
  type        = string
  default     = "autopilot"
  nullable    = false

  validation {
    condition     = contains(["autopilot", "standard"], var.mode)
    error_message = "Choose autopilot or standard."
  }
}

variable "location" {
  description = "Region for Autopilot or a single zone for Standard."
  type        = string
  nullable    = false

  validation {
    condition = var.mode == "autopilot" ? (
      can(regex("^[a-z]+-[a-z]+[0-9]+$", var.location))
    ) : can(regex("^[a-z]+-[a-z]+[0-9]+-[a-z]$", var.location))
    error_message = "Choose a region such as us-central1 for Autopilot or a zone such as us-central1-a for Standard."
  }
}

variable "name" {
  description = "GKE cluster name."
  type        = string
}

variable "network" {
  description = "VPC and subnetwork resource IDs, secondary range names and private control plane CIDR."
  type = object({
    network_id         = string
    subnetwork_id      = string
    pods_range         = string
    services_range     = string
    control_plane_cidr = string
  })
}

variable "node_service_account" {
  description = "Dedicated worker service account email from the foundation root."
  type        = string
}

variable "worker_pool" {
  description = "Fixed pool settings required for Standard. Omit for Autopilot."
  type = object({
    node_count   = number
    machine_type = string
  })
  default = null

  validation {
    condition     = (var.mode == "standard") == (var.worker_pool != null)
    error_message = "Provide a worker_pool only in Standard mode. Autopilot manages its own nodes."
  }
}

variable "deletion_protection" {
  description = "Require an explicit configuration change before destroying a protected cluster."
  type        = bool
  default     = true
}
