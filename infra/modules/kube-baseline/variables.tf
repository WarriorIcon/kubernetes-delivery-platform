variable "namespace" {
  description = "Dedicated workload namespace."
  type        = string
  nullable    = false

  validation {
    condition = (
      length(var.namespace) <= 63 &&
      can(regex("^[a-z0-9]([a-z0-9-]*[a-z0-9])?$", var.namespace)) &&
      !startswith(var.namespace, "kube-") && var.namespace != "default"
    )
    error_message = "Choose a dedicated DNS label outside the default and kube-* namespaces."
  }
}

variable "quota" {
  description = "Namespace pod and request ceilings. Positive storage allows one PVC up to the requested capacity."
  type = object({
    pods        = number
    cpu         = string
    memory      = string
    storage_gib = number
  })
  nullable = false

  validation {
    condition = (
      var.quota.pods >= 1 && floor(var.quota.pods) == var.quota.pods &&
      var.quota.storage_gib >= 0 && floor(var.quota.storage_gib) == var.quota.storage_gib
    )
    error_message = "Specify a positive whole pod count and a nonnegative whole storage capacity in GiB."
  }
}
