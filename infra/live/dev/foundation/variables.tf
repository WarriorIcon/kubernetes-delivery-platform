variable "project_id" {
  description = "Existing dev project ID from the bootstrap root."
  type        = string
  nullable    = false

  validation {
    condition     = can(regex("^[a-z][a-z0-9-]{4,28}[a-z0-9]$", var.project_id))
    error_message = "Use a 6 to 30 character project ID starting with a lowercase letter and ending with a lowercase letter or digit."
  }
}
