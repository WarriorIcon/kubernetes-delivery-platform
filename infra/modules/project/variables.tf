variable "project_id" {
  description = "Globally unique project ID."
  type        = string
  nullable    = false
}

variable "project_name" {
  description = "Editable display name."
  type        = string
  nullable    = false
}

variable "billing_account" {
  description = "Billing account ID for the new standalone project."
  type        = string
  sensitive   = true
  nullable    = false
}

variable "labels" {
  description = "Project labels for ownership and cost reporting."
  type        = map(string)
  default     = {}
  nullable    = false
}

variable "services" {
  description = "APIs managed for the lifetime of the project."
  type        = set(string)
  default     = []
  nullable    = false
}
