# Create a zonal Standard cluster on the caller's VPC and secondary ranges.
resource "google_container_cluster" "this" {
  project             = var.project_id
  name                = var.name
  location            = var.zone
  deletion_protection = var.deletion_protection

  # Skip the temporary default pool. workers.tf owns the only node pool.
  initial_node_count = 0

  network               = var.network.network_id
  subnetwork            = var.network.subnetwork_id
  networking_mode       = "VPC_NATIVE"
  datapath_provider     = "ADVANCED_DATAPATH"
  enable_shielded_nodes = true

  release_channel {
    channel = local.channel
  }

  ip_allocation_policy {
    cluster_secondary_range_name  = var.network.pods_range
    services_secondary_range_name = var.network.services_range
  }

  private_cluster_config {
    enable_private_nodes   = true
    master_ipv4_cidr_block = var.network.control_plane_cidr
  }

  control_plane_endpoints_config {
    dns_endpoint_config {
      # Allow IAM-authorized clients to connect over DNS from outside the VPC.
      allow_external_traffic    = true
      enable_k8s_tokens_via_dns = false
      enable_k8s_certs_via_dns  = false
    }

    ip_endpoints_config {
      # Require clients to use the DNS endpoint.
      enabled = false
    }
  }

  workload_identity_config {
    workload_pool = "${var.project_id}.svc.id.goog"
  }

  addons_config {
    gce_persistent_disk_csi_driver_config {
      enabled = true
    }
    http_load_balancing {
      # Leave public ingress provisioning outside the baseline.
      disabled = true
    }
  }

  lifecycle {
    precondition {
      condition     = local.supports_empty_cluster
      error_message = "The ${var.zone} REGULAR default (${local.default_version}) must be at least 1.36.4-gke.1469000 to skip the default node pool."
    }
  }
}
