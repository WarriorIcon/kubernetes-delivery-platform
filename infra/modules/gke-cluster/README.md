# GKE Standard cluster

Create one zonal cluster with private workers, a DNS-only control plane endpoint
and a separately managed node pool. The [dev cluster root](../../live/dev/cluster/main.tf)
combines this module with the [network module](../network/README.md).

## Usage

```hcl
module "gke" {
  source = "../../../modules/gke-cluster"

  project_id           = var.project_id
  name                 = local.name
  zone                 = var.zone
  network              = module.network.gke
  node_service_account = var.node_service_account
  machine_type         = var.machine_type
  node_count           = var.node_count
}
```

## Inputs

| Name | Purpose |
| --- | --- |
| `project_id`, `name`, `zone` | Target project with the Kubernetes Engine API enabled, cluster name and one Compute Engine zone. |
| `network` | VPC and subnet IDs, Pod and Service range names and control plane CIDR. |
| `node_service_account` | Dedicated worker account email. The caller needs permission to act as this account. |
| `machine_type`, `node_count` | Worker shape and steady-state count. Allow quota for one extra node during upgrades. |
| `deletion_protection` | Defaults to `true`. The disposable dev root explicitly selects `false`. |

## Outputs and constraints

Use `cluster_name` and `location` (the zone) with `gcloud container clusters get-credentials`
and `--dns-endpoint`. The name output depends on the worker pool. Clients need
IAM access to the DNS endpoint and authorization for their Kubernetes requests.

The module checks that the zone's REGULAR channel default is at least
`1.36.4-gke.1469000` before creating a cluster without a temporary default pool.
The Google provider's default labels apply to the cluster. GKE
[propagates cluster labels](https://cloud.google.com/kubernetes-engine/docs/how-to/creating-managing-labels#label_propagation)
to worker VMs and attached persistent disks.
