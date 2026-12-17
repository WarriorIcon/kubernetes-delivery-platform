# Manage Standard workers separately so pool changes can leave the control plane intact.
resource "google_container_node_pool" "workers" {
  count      = local.autopilot ? 0 : 1
  project    = var.project_id
  name       = "workers"
  location   = var.location
  cluster    = google_container_cluster.this.name
  node_count = var.worker_pool.node_count

  management {
    auto_repair  = true
    auto_upgrade = true
  }

  upgrade_settings {
    strategy = "SURGE"
    # Budget for one replacement node before draining the previous node.
    max_surge       = 1
    max_unavailable = 0
  }

  node_config {
    machine_type    = var.worker_pool.machine_type
    image_type      = "COS_CONTAINERD"
    service_account = var.node_service_account

    # IAM on the dedicated worker account limits the permissions of this scope.
    oauth_scopes = ["https://www.googleapis.com/auth/cloud-platform"]

    metadata = {
      disable-legacy-endpoints = "true"
    }

    boot_disk {
      disk_type = "pd-balanced"
      size_gb   = 30
    }

    workload_metadata_config {
      # Use Workload Identity Federation to separate pod and node credentials.
      mode = "GKE_METADATA"
    }

    shielded_instance_config {
      enable_secure_boot          = true
      enable_integrity_monitoring = true
    }
  }
}
