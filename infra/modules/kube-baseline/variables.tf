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
