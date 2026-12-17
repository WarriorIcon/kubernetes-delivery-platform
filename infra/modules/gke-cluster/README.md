# GKE cluster

The default creates a regional Autopilot cluster. Both modes use private
nodes, a DNS-only control plane, the REGULAR release channel and the supplied
VPC, secondary ranges and node identity. The [dev cluster root](../../live/dev/cluster/main.tf)
connects this module to the [network module](../network/README.md).

## Regional Autopilot

```hcl
module "gke" {
  source = "../../../modules/gke-cluster"

  project_id           = var.project_id
  name                 = local.name
  location             = "us-central1"
  network              = module.network.gke
  node_service_account = var.node_service_account
}
```

GKE provisions nodes for pending workloads. The module passes the
[dedicated node identity](https://docs.cloud.google.com/kubernetes-engine/docs/how-to/creating-an-autopilot-cluster)
through `cluster_autoscaling.auto_provisioning_defaults.service_account`.
Autopilot supplies [Dataplane V2](https://docs.cloud.google.com/kubernetes-engine/docs/how-to/dataplane-v2),
[Workload Identity Federation](https://docs.cloud.google.com/kubernetes-engine/docs/concepts/autopilot-security),
[Shielded Nodes](https://docs.cloud.google.com/kubernetes-engine/docs/how-to/shielded-gke-nodes)
and the [Persistent Disk CSI driver](https://docs.cloud.google.com/kubernetes-engine/docs/how-to/persistent-volumes/gce-pd-csi-driver).
The module leaves add-ons under GKE control. Keep services internal unless
you intend to provision a load balancer.
Enable the [Cloud DNS API](https://docs.cloud.google.com/kubernetes-engine/docs/how-to/cloud-dns#before_you_begin)
in the project before provisioning.

## Zonal Standard

To manage a fixed pool, use these settings in the same module call.
Replace the regional `location` with a zone in the subnet's region.

```hcl
mode        = "standard"
location    = "us-central1-a"
worker_pool = { node_count = 2, machine_type = "e2-standard-2" }
```

Standard reserves one extra worker during surge upgrades and disables the
HTTP load balancing add-on. To skip a temporary default pool, the zone's
REGULAR default must be at least [1.36.4-gke.1469000](https://github.com/hashicorp/terraform-provider-google/blob/v8.12.0/website/docs/r/container_cluster.html.markdown#example-usage---with-a-separately-managed-node-pool-recommended).
The module checks this version only for Standard.

## Inputs

| Name | Purpose |
| --- | --- |
| `project_id`, `name` | Target project with the Kubernetes Engine API enabled and the cluster name. |
| `mode`, `location` | `autopilot` (default) requires a region. `standard` requires a zone. |
| `network` | VPC and subnet IDs, Pod and Service range names and control plane CIDR. |
| `node_service_account` | Dedicated worker account email. The caller needs permission to act as this account. |
| `worker_pool` | Required for Standard. Omit for Autopilot. |
| `deletion_protection` | Defaults to `true`. The disposable dev root explicitly selects `false`. |

## Outputs and constraints

Use `cluster_name` and `location` with `gcloud container clusters get-credentials`
and the `--location` and `--dns-endpoint` flags. The `mode` output identifies
the selected operating mode. Clients need IAM access to the DNS endpoint
and authorization for their Kubernetes requests.

The Google provider's default labels apply to the cluster. GKE
[propagates cluster labels](https://cloud.google.com/kubernetes-engine/docs/how-to/creating-managing-labels#label_propagation)
to worker VMs and attached persistent disks.

**Changing mode or location replaces the cluster.** Preserve workload data,
review the teardown plan and regenerate credentials for the new cluster.
