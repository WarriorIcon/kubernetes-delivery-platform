# Store each dev root's state and recovery versions in one protected bucket.
resource "google_storage_bucket" "state" {
  project = module.project.project_id
  # Bucket names are publicly visible. Keep the project identifiers out of the name.
  name     = "tfstate-dev-${substr(sha256(module.project.number), 0, 24)}"
  location = "US-CENTRAL1"

  # Manage object access through IAM and disable per-object ACLs.
  uniform_bucket_level_access = true
  public_access_prevention    = "enforced"
  # Keep provider protection if this resource block is removed.
  deletion_policy = "PREVENT"
  # Refuse to empty the bucket during deletion.
  force_destroy = false

  versioning {
    # Retain earlier state snapshots for recovery.
    enabled = true
  }

  # Remove archived generations only after 30 days and five newer versions.
  # A bucket-wide retention lock would also prevent lock file removal.
  lifecycle_rule {
    action {
      type = "Delete"
    }

    condition {
      with_state                 = "ARCHIVED"
      days_since_noncurrent_time = 30
      num_newer_versions         = 5
    }
  }

  lifecycle {
    # Reject plans that would destroy or replace the bucket.
    prevent_destroy = true
  }
}
