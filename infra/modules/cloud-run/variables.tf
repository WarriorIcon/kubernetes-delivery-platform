variable "project_id" {
  description = "Project with the IAM and Cloud Run APIs enabled."
  type        = string
  nullable    = false
}

variable "region" {
  description = "Region for the Cloud Run service."
  type        = string
  nullable    = false
}

variable "name" {
  description = "Service name and prefix for generated revisions."
  type        = string
  nullable    = false
}

variable "account_id" {
  description = "Unique account ID for the dedicated runtime identity."
  type        = string
  nullable    = false
}

variable "image" {
  description = "Immutable reference to a container listening on port 8080."
  type        = string
  nullable    = false

  validation {
    condition     = can(regex("^[^@[:space:]]+@sha256:[0-9a-f]{64}$", var.image))
    error_message = "Use a verified registry image reference with a full SHA-256 digest."
  }
}

variable "routes" {
  description = "Traffic percentages by existing revision. An empty list sends 100% to the latest revision."
  type = list(object({
    revision = string
    percent  = number
  }))
  default  = []
  nullable = false

  validation {
    condition = length(var.routes) == 0 ? true : (
      length(distinct(var.routes[*].revision)) == length(var.routes) &&
      sum(var.routes[*].percent) == 100 &&
      alltrue([for route in var.routes :
        startswith(route.revision, "${var.name}-") &&
        can(regex("^[a-z][a-z0-9-]{1,61}[a-z0-9]$", route.revision)) &&
        route.percent > 0 && floor(route.percent) == route.percent
      ])
    )
    error_message = "Select distinct revisions of this service with positive whole percentages adding up to 100."
  }
}

variable "deletion_protection" {
  description = "Require an explicit policy change before destroying a protected service."
  type        = bool
  default     = true
  nullable    = false
}
