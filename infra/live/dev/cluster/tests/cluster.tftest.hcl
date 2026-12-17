mock_provider "google" {
  override_during = plan

  mock_data "google_container_engine_versions" {
    defaults = {
      release_channel_default_version = { REGULAR = "1.36.4-gke.1469000" }
    }
  }

  mock_resource "google_compute_network" {
    override_during = plan
    defaults = {
      id = "projects/example-dev-000001/global/networks/kdp-dev-vpc"
    }
  }

  mock_resource "google_compute_subnetwork" {
    override_during = plan
    defaults = {
      id        = "projects/example-dev-000001/regions/us-central1/subnetworks/kdp-dev-nodes"
      self_link = "https://www.googleapis.com/compute/v1/projects/example-dev-000001/regions/us-central1/subnetworks/kdp-dev-nodes"
    }
  }
}

variables {
  project_id           = "example-dev-000001"
  node_service_account = "kdp-dev-gke-nodes@example-dev-000001.iam.gserviceaccount.com"
}

run "reject_undersized_shared_core_pool" {
  command = plan

  variables {
    mode         = "standard"
    machine_type = "e2-medium"
    node_count   = 2
  }

  expect_failures = [var.machine_type]
}

run "dev_defaults" {
  command = plan

  assert {
    condition = local.labels == {
      application = "kubernetes-delivery-platform"
      environment = "dev"
      managed_by  = "terraform"
    }
    error_message = "Keep the standard dev labels on supported cluster resources."
  }

  assert {
    condition = (
      output.cluster_name == "kdp-dev" &&
      output.mode == "autopilot" &&
      output.location == "us-central1" &&
      local.region == output.location
    )
    error_message = "Dev defaults to a regional Autopilot cluster and a network in the same region."
  }
}

run "autopilot_region" {
  command = plan

  variables {
    region = "us-east1"
  }

  assert {
    condition     = output.location == "us-east1" && local.region == "us-east1"
    error_message = "Autopilot placement follows the chosen region."
  }
}

run "reject_unknown_mode" {
  command = plan
  variables {
    mode = "automatic"
  }
  expect_failures = [var.mode]
}

run "reject_autopilot_zone" {
  command = plan
  variables {
    zone = "us-central1-b"
  }
  expect_failures = [var.zone]
}

run "reject_zone_as_region" {
  command = plan
  variables {
    region = "us-central1-a"
  }
  expect_failures = [var.region]
}

run "reject_autopilot_worker_count" {
  command = plan
  variables {
    node_count = 3
  }
  expect_failures = [var.node_count]
}

run "reject_autopilot_machine_type" {
  command = plan
  variables {
    machine_type = "e2-standard-4"
  }
  expect_failures = [var.machine_type]
}

run "standard_zone_keeps_worker_defaults" {
  command = plan

  variables {
    mode = "standard"
    zone = "us-east1-b"
  }

  assert {
    condition = (
      output.mode == "standard" &&
      output.location == "us-east1-b" &&
      local.region == "us-east1" &&
      var.machine_type == "e2-standard-2" &&
      var.node_count == 2
    )
    error_message = "A zone override changes the network region and keeps the worker defaults."
  }
}

run "reject_standard_region_override" {
  command = plan
  variables {
    mode   = "standard"
    region = "us-east1"
  }
  expect_failures = [var.region]
}

run "reject_region_as_zone" {
  command = plan

  variables {
    mode = "standard"
    zone = "us-central1"
  }

  expect_failures = [var.zone]
}

run "reject_unsupported_machine_type" {
  command = plan

  variables {
    mode         = "standard"
    machine_type = "e2-standard-8"
  }

  expect_failures = [var.machine_type]
}

run "standard_custom_pool" {
  command = plan
  variables {
    mode         = "standard"
    zone         = "us-central1-b"
    machine_type = "e2-medium"
    node_count   = 3
  }

  assert {
    condition     = output.location == "us-central1-b" && local.region == "us-central1"
    error_message = "Use the supplied zone for the cluster and its parent region for the network."
  }
}

run "network" {
  command = plan
  module {
    source = "../../../modules/network"
  }

  variables {
    name   = "kdp-dev"
    region = "us-central1"
  }

  assert {
    condition = (
      !google_compute_network.cluster.auto_create_subnetworks &&
      google_compute_subnetwork.cluster.private_ip_google_access &&
      google_compute_subnetwork.cluster.ip_cidr_range == "10.42.0.0/24" &&
      output.gke.control_plane_cidr == "10.42.2.0/28" &&
      toset([for subnet in google_compute_subnetwork.cluster.secondary_ip_range : subnet.ip_cidr_range]) ==
      toset(["10.42.1.0/24", "10.42.16.0/20"])
    )
    error_message = "Use isolated node, Pod, Service and control-plane ranges and Private Google Access."
  }

  assert {
    condition = (
      google_compute_router_nat.outbound.source_subnetwork_ip_ranges_to_nat == "LIST_OF_SUBNETWORKS" &&
      one(google_compute_router_nat.outbound.subnetwork).name == google_compute_subnetwork.cluster.self_link &&
      contains(one(google_compute_router_nat.outbound.subnetwork).source_ip_ranges_to_nat, "ALL_IP_RANGES")
    )
    error_message = "Provide registry egress only for the dev subnet and its secondary ranges."
  }
}

run "autopilot_cluster" {
  command = plan
  module {
    source = "../../../modules/gke-cluster"
  }

  variables {
    name     = "kdp-dev"
    location = "us-central1"
    network  = run.network.gke
  }

  assert {
    condition = (
      google_container_cluster.this.enable_autopilot &&
      google_container_cluster.this.location == "us-central1" &&
      google_container_cluster.this.release_channel[0].channel == "REGULAR" &&
      google_container_cluster.this.cluster_autoscaling[0].auto_provisioning_defaults[0].service_account == var.node_service_account &&
      length(google_container_node_pool.workers) == 0 &&
      length(data.google_container_engine_versions.zone) == 0
    )
    error_message = "GKE must provision regional Autopilot nodes using the dedicated account without any Standard pool or version lookup."
  }

  assert {
    condition = (
      google_container_cluster.this.deletion_protection &&
      google_container_cluster.this.network == var.network.network_id &&
      google_container_cluster.this.subnetwork == var.network.subnetwork_id &&
      google_container_cluster.this.networking_mode == "VPC_NATIVE" &&
      google_container_cluster.this.ip_allocation_policy[0].cluster_secondary_range_name == var.network.pods_range &&
      google_container_cluster.this.ip_allocation_policy[0].services_secondary_range_name == var.network.services_range &&
      google_container_cluster.this.private_cluster_config[0].enable_private_nodes &&
      google_container_cluster.this.private_cluster_config[0].master_ipv4_cidr_block == var.network.control_plane_cidr &&
      google_container_cluster.this.control_plane_endpoints_config[0].dns_endpoint_config[0].allow_external_traffic &&
      !google_container_cluster.this.control_plane_endpoints_config[0].ip_endpoints_config[0].enabled &&
      !google_container_cluster.this.control_plane_endpoints_config[0].dns_endpoint_config[0].enable_k8s_tokens_via_dns &&
      !google_container_cluster.this.control_plane_endpoints_config[0].dns_endpoint_config[0].enable_k8s_certs_via_dns
    )
    error_message = "Keep deletion protection, reserved ranges, private nodes and IAM-only DNS access on Autopilot."
  }
}

run "standard_cluster_and_workers" {
  command = plan
  module {
    source = "../../../modules/gke-cluster"
  }

  variables {
    mode        = "standard"
    name        = "kdp-dev"
    location    = "us-central1-a"
    network     = run.network.gke
    worker_pool = { node_count = 3, machine_type = "e2-standard-4" }
  }

  assert {
    condition = (
      google_container_cluster.this.deletion_protection &&
      !google_container_cluster.this.enable_autopilot &&
      length(google_container_node_pool.workers) == 1 &&
      google_container_cluster.this.initial_node_count == 0 &&
      google_container_cluster.this.private_cluster_config[0].enable_private_nodes &&
      google_container_cluster.this.control_plane_endpoints_config[0].dns_endpoint_config[0].allow_external_traffic &&
      !google_container_cluster.this.control_plane_endpoints_config[0].ip_endpoints_config[0].enabled &&
      !google_container_cluster.this.control_plane_endpoints_config[0].dns_endpoint_config[0].enable_k8s_tokens_via_dns &&
      !google_container_cluster.this.control_plane_endpoints_config[0].dns_endpoint_config[0].enable_k8s_certs_via_dns
    )
    error_message = "Default the module to protected clusters with private workers and IAM-only DNS access."
  }

  assert {
    condition = (
      google_container_cluster.this.datapath_provider == "ADVANCED_DATAPATH" &&
      google_container_cluster.this.networking_mode == "VPC_NATIVE" &&
      google_container_cluster.this.ip_allocation_policy[0].cluster_secondary_range_name == "kdp-dev-pods" &&
      google_container_cluster.this.ip_allocation_policy[0].services_secondary_range_name == "kdp-dev-services" &&
      google_container_cluster.this.addons_config[0].gce_persistent_disk_csi_driver_config[0].enabled
    )
    error_message = "Require Dataplane V2, reserved secondary ranges and Persistent Disk CSI."
  }

  assert {
    condition = (
      google_container_cluster.this.workload_identity_config[0].workload_pool == "${var.project_id}.svc.id.goog" &&
      google_container_node_pool.workers[0].node_config[0].service_account == var.node_service_account &&
      google_container_node_pool.workers[0].node_config[0].workload_metadata_config[0].mode == "GKE_METADATA" &&
      google_container_node_pool.workers[0].node_config[0].shielded_instance_config[0].enable_secure_boot
    )
    error_message = "Keep workload identity separate from the hardened worker identity."
  }

  assert {
    condition = (
      google_container_node_pool.workers[0].node_count == var.worker_pool.node_count &&
      google_container_node_pool.workers[0].node_config[0].machine_type == var.worker_pool.machine_type &&
      google_container_node_pool.workers[0].location == var.location &&
      google_container_node_pool.workers[0].management[0].auto_repair &&
      google_container_node_pool.workers[0].management[0].auto_upgrade &&
      google_container_node_pool.workers[0].upgrade_settings[0].max_surge == 1 &&
      google_container_node_pool.workers[0].upgrade_settings[0].max_unavailable == 0
    )
    error_message = "Managed worker upgrades should add one surge worker with zero unavailability."
  }
}

run "reject_old_control_plane" {
  command = plan
  module {
    source = "../../../modules/gke-cluster"
  }

  variables {
    mode        = "standard"
    name        = "kdp-dev"
    location    = "us-central1-a"
    network     = run.network.gke
    worker_pool = { node_count = 2, machine_type = "e2-standard-2" }
  }

  override_data {
    target = data.google_container_engine_versions.zone
    values = {
      release_channel_default_version = { REGULAR = "1.36.4-gke.1468999" }
    }
  }
  expect_failures = [google_container_cluster.this]
}

run "reject_cross_project_identity" {
  command = plan
  variables {
    node_service_account = "kdp-dev-gke-nodes@example-prod-000001.iam.gserviceaccount.com"
  }
  expect_failures = [var.node_service_account]
}

run "reject_oversized_pool" {
  command = plan
  variables {
    mode       = "standard"
    node_count = 4
  }
  expect_failures = [var.node_count]
}

run "reject_other_identity_in_dev" {
  command = plan
  variables {
    node_service_account = "project-admin@example-dev-000001.iam.gserviceaccount.com"
  }
  expect_failures = [var.node_service_account]
}
