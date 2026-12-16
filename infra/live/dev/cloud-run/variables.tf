variable "project_id" {
  description = "Existing project from the dev bootstrap."
  type        = string
  nullable    = false

  validation {
    condition     = can(regex("^[a-z][a-z0-9-]{4,28}[a-z0-9]$", var.project_id))
    error_message = "Use the Google Cloud project ID from the bootstrap output."
  }
}

variable "phase" {
  description = "Explicit rollout decision. Use stable once to create the first revision."
  type        = string
  nullable    = false

  validation {
    condition     = contains(["stable", "stage", "canary", "half", "promote", "rollback"], var.phase)
    error_message = "Choose stable, stage, canary, half, promote or rollback."
  }
}

variable "stable_revision" {
  description = "Short revision name saved after the stable deployment."
  type        = string
  default     = ""
  nullable    = false

  validation {
    condition     = var.phase == "stable" ? var.stable_revision == "" : startswith(var.stable_revision, "${local.name}-")
    error_message = "Omit stable_revision for stable. For all subsequent phases supply the recorded original revision name."
  }
}

variable "candidate_revision" {
  description = "Short revision name saved after stage. Required before routing any traffic to the candidate."
  type        = string
  default     = ""
  nullable    = false

  validation {
    condition = var.candidate_revision == "" ? !contains(["canary", "half", "promote"], var.phase) : (
      !contains(["stable", "stage"], var.phase) &&
      startswith(var.candidate_revision, "${local.name}-") &&
      var.candidate_revision != var.stable_revision
    )
    error_message = "Record a distinct candidate from stage before canary, half or promote. It is optional for rollback."
  }
}
