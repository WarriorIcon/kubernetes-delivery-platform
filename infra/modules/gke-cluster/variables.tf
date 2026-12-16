variable "project_id" {
  description = "Project where foundation enabled the Kubernetes Engine API."
  type        = string
}

variable "zone" {
  description = "A single Compute Engine zone, so the worker count applies once."
  type        = string

  validation {
    condition     = can(regex("^[a-z]+-[a-z]+[0-9]+-[a-z]$", var.zone))
    error_message = "Specify a zone such as us-central1-a. Regional or multi-zone deployments require separate sizing."
  }
}

variable "name" {
  description = "Zonal GKE Standard cluster name."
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

variable "node_count" {
  description = "Steady-state worker count in the selected zone."
  type        = number
}

variable "machine_type" {
  description = "Worker machine type supporting balanced persistent disks."
  type        = string
}

variable "deletion_protection" {
  description = "Require an explicit configuration change before destroying a protected cluster."
  type        = bool
  default     = true
}
