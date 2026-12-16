# GKE network

Create a custom VPC, one regional subnet and Cloud NAT for private workers.
The [dev cluster root](../../live/dev/cluster/main.tf) owns the network and the
cluster together so it can retire the egress gateway with its consumers.

## Usage

```hcl
module "network" {
  source = "../../../modules/network"

  project_id = var.project_id
  name       = local.name
  region     = local.region
}
```

## Inputs and address plan

Supply the owning `project_id`, a resource `name` prefix and the `region` containing
the cluster zone. The Compute Engine API must be enabled. Optional `address_space`
defaults to `10.42.0.0/16`. Select a dedicated IPv4 /16 that avoids overlaps with
connected networks.

| Allocation | Default CIDR |
| --- | --- |
| Nodes, primary subnet range | `10.42.0.0/24` |
| Services, secondary range | `10.42.1.0/24` |
| Private control plane, reserved for GKE | `10.42.2.0/28` |
| Pods, secondary range | `10.42.16.0/20` |

## Output and scope

Pass `module.network.gke` to the [GKE module](../gke-cluster/README.md). The
object contains `network_id`, `subnetwork_id`, `pods_range`, `services_range`
and `control_plane_cidr`. Terraform waits for the NAT gateway before passing
this output to the cluster.

Cloud NAT allocates external addresses automatically and covers all ranges
of this subnet. Budget for the gateway, addresses and outbound traffic.
Apply any destination restrictions separately.
