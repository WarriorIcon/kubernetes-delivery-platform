variable "project_id" {
  description = "Existing project from the dev bootstrap."
  type        = string
  nullable    = false

  validation {
    condition     = can(regex("^[a-z][a-z0-9-]{4,28}[a-z0-9]$", var.project_id))
    error_message = "Use the Google Cloud project ID from the bootstrap output."
  }
}

variable "service_name" {
  description = "Cloud Run service name and prefix for its generated revisions."
  type        = string
  default     = "kdp-dev-hello"
  nullable    = false

  validation {
    condition     = can(regex("^[a-z]([a-z0-9-]{0,47}[a-z0-9])?$", var.service_name))
    error_message = "Use 1–49 lowercase letters, digits or hyphens. Start with a letter and end with a letter or digit."
  }
}

variable "region" {
  description = "Google Cloud region supporting Cloud Run."
  type        = string
  default     = "us-central1"
  nullable    = false

  validation {
    condition     = can(regex("^[a-z]+-[a-z]+[0-9]+$", var.region))
    error_message = "Supply a Google Cloud region such as us-central1."
  }
}

variable "account_id" {
  description = "ID for a new runtime service account with no project roles."
  type        = string
  default     = "kdp-dev-run"
  nullable    = false

  validation {
    condition     = can(regex("^[a-z][a-z0-9-]{4,28}[a-z0-9]$", var.account_id))
    error_message = "Use 6–30 lowercase letters, digits or hyphens. Start with a letter and end with a letter or digit."
  }
}

variable "stable_image" {
  description = "Release A. Override both images together or keep Google's hello-app 1.0 and 2.0."
  type        = string
  default     = "us-docker.pkg.dev/google-samples/containers/gke/hello-app@sha256:649188051906c9df7f87fb2ef04a21acbdb009c0877fa67b3132b83230411f6e"
  nullable    = false

  validation {
    condition     = can(regex("^[^@[:space:]]+/[^@[:space:]]+@sha256:[0-9a-f]{64}$", var.stable_image))
    error_message = "Pin the stable image by its full SHA-256 digest."
  }
}

variable "candidate_image" {
  description = "Release B. Supply a distinct digest alongside the stable image."
  type        = string
  default     = "us-docker.pkg.dev/google-samples/containers/gke/hello-app@sha256:9b987009d04eb8f9ad3cc525a8e668ce985ce83fec015180a0619396127993fa"
  nullable    = false

  validation {
    condition     = can(regex("^[^@[:space:]]+/[^@[:space:]]+@sha256:[0-9a-f]{64}$", var.candidate_image))
    error_message = "Pin the candidate image by its full SHA-256 digest."
  }

  # Both defaults must travel together, even before the first stable deployment.
  validation {
    condition = (
      (var.stable_image == "us-docker.pkg.dev/google-samples/containers/gke/hello-app@sha256:649188051906c9df7f87fb2ef04a21acbdb009c0877fa67b3132b83230411f6e") ==
      (var.candidate_image == "us-docker.pkg.dev/google-samples/containers/gke/hello-app@sha256:9b987009d04eb8f9ad3cc525a8e668ce985ce83fec015180a0619396127993fa")
    )
    error_message = "Set both stable_image and candidate_image to your own releases or leave both at their sample defaults."
  }

  # Check content identity even when the same image is mirrored in two registries.
  validation {
    condition     = try(split("@", var.candidate_image)[1] != split("@", var.stable_image)[1], true)
    error_message = "Choose different digests for the two releases."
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
    condition     = var.phase == "stable" ? var.stable_revision == "" : startswith(var.stable_revision, "${var.service_name}-")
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
      startswith(var.candidate_revision, "${var.service_name}-") &&
      var.candidate_revision != var.stable_revision
    )
    error_message = "Record a distinct candidate from stage before canary, half or promote. It is optional for rollback."
  }
}
