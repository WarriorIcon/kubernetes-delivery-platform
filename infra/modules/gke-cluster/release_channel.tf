# Check the zone's REGULAR version before requesting a cluster without a default pool.
data "google_container_engine_versions" "zone" {
  project  = var.project_id
  location = var.zone
}

locals {
  channel = "REGULAR"
  # Creating a Standard cluster without a default pool requires 1.36.4-gke.1469000+.
  default_version = data.google_container_engine_versions.zone.release_channel_default_version[local.channel]
  version_parts   = [for n in regexall("[0-9]+", local.default_version) : tonumber(n)]
  supports_empty_cluster = (
    local.version_parts[0] > 1 || local.version_parts[1] > 36 ||
    (local.version_parts[1] == 36 && (
      local.version_parts[2] > 4 ||
      (local.version_parts[2] == 4 && local.version_parts[3] >= 1469000)
    ))
  )
}
