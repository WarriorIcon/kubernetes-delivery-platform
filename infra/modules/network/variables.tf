variable "project_id" {
  description = "Project that owns the VPC, subnet and regional NAT gateway."
  type        = string
}

variable "region" {
  description = "Region containing the cluster zone."
  type        = string
}

variable "name" {
  description = "Resource name prefix for one isolated cluster network."
  type        = string
}

variable "address_space" {
  description = "Dedicated IPv4 /16. Choose a range that does not overlap connected networks."
  type        = string
  default     = "10.42.0.0/16"

  validation {
    condition     = can(cidrnetmask(var.address_space)) && endswith(var.address_space, "/16")
    error_message = "Provide an IPv4 /16 to partition between nodes, Pods, Services and the control plane."
  }
}
