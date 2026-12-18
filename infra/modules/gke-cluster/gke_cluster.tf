locals {
  autopilot = var.mode == "autopilot"
}

resource "google_container_cluster" "this" {
  project             = var.project_id
  name                = var.name
  location            = var.location
  enable_autopilot    = local.autopilot
  deletion_protection = var.deletion_protection

  # Only Standard provisions a separate pool in workers.tf.
  initial_node_count = local.autopilot ? null : 0

  network           = var.network.network_id
  subnetwork        = var.network.subnetwork_id
  networking_mode   = "VPC_NATIVE"
  datapath_provider = local.autopilot ? null : "ADVANCED_DATAPATH"

  # The provider defaults Shielded Nodes to true. Setting it conflicts with Autopilot.
  dynamic "cluster_autoscaling" {
    for_each = local.autopilot ? [1] : []
    content {
      auto_provisioning_defaults {
        service_account = var.node_service_account
      }
    }
  }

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

  # GKE manages Workload Identity and these add-ons in Autopilot.
  dynamic "workload_identity_config" {
    for_each = local.autopilot ? [] : [1]
    content {
      workload_pool = "${var.project_id}.svc.id.goog"
    }
  }

  dynamic "addons_config" {
    for_each = local.autopilot ? [] : [1]
    content {
      gce_persistent_disk_csi_driver_config {
        enabled = true
      }
      http_load_balancing {
        disabled = true
      }
    }
  }

  lifecycle {
    precondition {
      condition     = local.supports_empty_cluster
      error_message = "The ${var.location} REGULAR default (${local.default_version}) must be at least 1.36.4-gke.1469000 to skip the default node pool."
    }
  }
}
