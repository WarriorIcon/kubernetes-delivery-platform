# GKE network

Create a [custom VPC](vpc.tf), one [regional subnet](subnets.tf) and [Cloud NAT](nat.tf) for private workers.
The [dev cluster root](../../live/dev/cluster/gke.tf) owns the network and the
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

Each `cidrsubnet(var.address_space, newbits, netnum)` starts from the same
[address space](variables.tf). Add `newbits` to 16, then select block `netnum` counting from zero.

| Allocation | newbits | netnum | Default CIDR |
| --- | ---: | ---: | --- |
| [Nodes, primary range](subnets.tf) | 8 | 0 | `10.42.0.0/24` |
| [Services, secondary range](subnets.tf) | 8 | 1 | `10.42.1.0/24` |
| [Private control plane](outputs.tf) | 12 | 32 | `10.42.2.0/28` |
| [Pods, secondary range](subnets.tf) | 4 | 1 | `10.42.16.0/20` |

## Output and scope

Pass `module.network.gke` to the [GKE module](../gke-cluster/README.md). The
object contains `network_id`, `subnetwork_id`, `pods_range`, `services_range`
and `control_plane_cidr`. Terraform waits for the NAT gateway before passing
this output to the cluster.

Cloud NAT allocates external addresses automatically and covers all ranges
of this subnet. Budget for the gateway, addresses and outbound traffic.
Apply any destination restrictions separately.
