# GKE configuration

[gke.tf](gke.tf) connects the [network](../../../modules/network/README.md) to the
[GKE cluster](../../../modules/gke-cluster/gke_cluster.tf). The [backend](backend.tf)
selects the `dev/cluster` prefix. [Initialization](../../../../scripts/dev.py) supplies
the bootstrap bucket and writes the project ID and foundation node identity to
the ignored `upstream.auto.tfvars.json` for planning.

## Choose GKE placement

The default is **regional Autopilot in `us-central1`**. No extra file is required. GKE selects and manages worker capacity as pods are scheduled. The [cluster module](../../../modules/gke-cluster/) applies a dedicated node identity, private nodes, DNS-only control plane access and a VPC with Cloud NAT.

For a different region, set `region` in an ignored `infra/live/dev/cluster/terraform.tfvars`. For explicit node pool control, use the following **instead**.

```hcl
mode         = "standard"
zone         = "us-central1-a"
machine_type = "e2-standard-2"
node_count   = 2
```

Standard derives the region from the zone and uses a fixed worker pool with auto-repair and upgrades. Allow one additional worker during upgrades. The [version check](../../../modules/gke-cluster/release_channel.tf) runs only for Standard.

**Choose before creating the cluster.** A change of mode or location can replace the cluster. Keep these settings through teardown. The project and worker identity come from the generated `upstream.auto.tfvars.json`. The saved-plan check compares the effective settings against the plan before apply.

## Cluster mode and scaling

[Evaluate Autopilot first](https://docs.cloud.google.com/kubernetes-engine/docs/concepts/choose-cluster-mode) for services that can run within its [security restrictions](https://docs.cloud.google.com/kubernetes-engine/docs/concepts/autopilot-security). Choose Standard for requirements such as direct node control or unsupported host-level agents. Neither bundled workload requires that access.

| Control | Owner | Default |
| --- | --- | --- |
| Node capacity | GKE in Autopilot, Terraform in Standard | Regional managed capacity or a zonal fixed pool |
| API replicas | [Horizontal Pod Autoscaler](https://kubernetes.io/docs/concepts/workloads/autoscaling/horizontal-pod-autoscale/) | 2–3 pods targeting 70% of requested CPU. Argo CD does not set a fixed replica count. |
| CPU and memory | Workload manifests | 100m CPU and 128 MiB requested per API pod. [Autopilot may adjust requests](https://docs.cloud.google.com/kubernetes-engine/docs/concepts/autopilot-resource-requests). |
| Rightsizing | Operator | [Optional VPA recommendations](../../../../docs/delivery.md#inspect-scaling) for the Go API. No automatic resizing. |

The [application quota](../../../../deploy/kubernetes-baseline/namespaces/base/quota.yaml) allows sixteen pods, two requested CPUs and 4 GiB of requested memory. Preview checks each service at the HPA maximum, one surge pod, a full terminating replica set and one probe. It estimates general-purpose Autopilot bursting requests. Admission changes and repeated overlapping updates can require extra headroom. Check database connection limits before increasing replicas. [GKE pricing](https://cloud.google.com/kubernetes-engine/pricing) distinguishes the management fee from compute. Budget separately for storage, addresses, NAT and traffic.

## Upgrade from bootstrap settings

1. If you have only bootstrapped the project, remove the old `gke` block from the ignored bootstrap inputs. Keep Autopilot defaults or move any required Standard settings into this root as shown above.
2. Review a fresh bootstrap plan. Expect only removal of the obsolete `gke` output and no managed resource changes. Apply the reviewed output change and verify a clean plan. Do not repeat state migration.
3. Existing Standard cluster? Preserve its original zone, worker count and machine type and explicitly set `mode = "standard"` **before planning**. Verify the original backend and require a no-replacement plan. Do not apply Autopilot defaults over an existing cluster.
4. If an earlier version of Terraform manages Kubernetes objects, retire that deployment on the original revision first. The [new workflow](../../../../docs/google-cloud.md#retire-dev-compute) requires empty or unused legacy namespace state.
