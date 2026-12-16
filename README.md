# Kubernetes Delivery Platform

Provision a private-node GKE cluster on Google Cloud with Terraform. Give the
API and database separate namespaces, limit what each can consume, and test
which requests cross the boundary.

**Delivery goal.** Build [Go URL Shortener](https://github.com/WarriorIcon/go-url-shortener)
in GitHub Actions and publish to GitHub Container Registry (GHCR). A reviewed
Git change will pin the image digest. Argo CD will reconcile that release on GKE.
The rollback test will restore the previous Git revision and verify that a link
created before deployment still redirects to the same destination.

[Verify locally](#quick-start) · [Provision GKE](docs/google-cloud.md) ·
[Roll out on Cloud Run](docs/cloud-run.md) · [Inspect local results](docs/results.md)

## Project status

| Scope | Evidence |
| --- | --- |
| **Verified locally** | On a three-node kind cluster with Calico, two clients reached the same Service. After applying the [ingress policies](docs/network-policy.md), only the allowed client received an HTTP response. [See the results](docs/results.md). |
| **Implemented and mock-tested** | Terraform defines a project, budget, versioned state, network, GKE cluster and namespace baseline. A separate Cloud Run example shifts traffic between two sample revisions. Live provisioning, routing and teardown still need verification. |
| **Next milestone** | Deploy the Go service and PostgreSQL, then demonstrate an Argo CD rollout and rollback under continuous client checks. The current baseline creates the policies ahead of those workloads. |

## Infrastructure and delivery

```mermaid
flowchart LR
    Source["Reviewed source"] --> CI["Public CI · validation only"]
    Source --> Operator["Private Terraform session"]
    Operator --> Bootstrap["Project · budget · GCS state"]
    Bootstrap --> Foundation["GKE APIs · node identity"]
    Foundation --> Cluster["VPC · NAT · zonal GKE"]
    Cluster --> Platform["Namespaces · quotas · RBAC"]
    Bootstrap --> Run["Cloud Run · separate sample"]
    Platform -.-> Release["Planned · Argo CD release"]
    Pin["Reviewed Git revision + GHCR digest"] -.-> Release
```

## Quick start

From the repository root on Linux or WSL, run the checks without cloud
credentials. Install Make, Python 3.10+ with PyYAML, kubectl and Terraform
1.11+ (tested on 1.17.3). Terraform downloads the locked providers.

```bash
make render              # Inspect the Kubernetes manifests
make validate            # Check the manifests and operator safeguards
make validate-terraform  # Check formatting, initialize without backends and run mock plans
```

| Goal | Start here | Additional requirements |
| --- | --- | --- |
| Reproduce cross-node network isolation | [Create a three-node kind cluster](docs/local-cluster.md), then [run both clients](docs/network-policy.md) | Docker and kind |
| Provision GKE and the namespace baseline | [Dev operator guide](docs/google-cloud.md) | Bash, Google Cloud CLI, GKE auth plugin and a billing account |
| Stage, promote and roll back a serverless revision | [Cloud Run guide](docs/cloud-run.md) | Bash, Google Cloud CLI with Cloud Run proxy, curl and a billing account |

For either cloud path, `make prepare-dev` copies the reviewed Terraform
source and an [input template](infra/bootstrap/dev/terraform.tfvars.example)
outside Git. It performs no cloud operations. Review the project, cost
and permissions before applying each plan.

## Terraform layout

Each root owns a separate state prefix in one versioned bucket. Choose
either path after bootstrap. GKE and Cloud Run can be retired independently.

| Root | Responsibility | Lifetime |
| --- | --- | --- |
| [bootstrap](infra/bootstrap/dev/) | Standalone project, billing, shared APIs, budget and state storage | Protected |
| [foundation](infra/live/dev/foundation/) | GKE APIs and a dedicated worker identity | Retained across GKE sessions |
| [cluster](infra/live/dev/cluster/) | VPC, subnet, outbound NAT, zonal GKE Standard and worker pool | [Disposable](docs/google-cloud.md#retire-dev-compute) |
| [platform](infra/live/dev/platform/) | Application and database namespaces, quotas, service accounts, RBAC and ingress policies | Retire before the cluster |
| [cloud-run](infra/live/dev/cloud-run/) | Authenticated sample service, runtime identity and revision traffic | [Disposable](docs/cloud-run.md#retire-cloud-run) |

## Design decisions

- **Access.** [Public CI](.github/workflows/validate.yml) has read-only
  repository access and no cloud credentials. The operator reviews live
  plans privately. The [GKE control plane](infra/modules/gke-cluster/)
  uses IAM-authorized DNS access with direct IP access disabled.
  Private workers reach registries through [Cloud NAT](infra/modules/network/nat.tf).
- **Workload isolation.** The [ingress rules](infra/live/dev/platform/network_policy.tf)
  admit probes to the API and allow the API and migration job to reach
  PostgreSQL on TCP 5432. The [namespace baseline](infra/modules/kube-baseline/)
  limits storage claims and blocks NodePort and LoadBalancer Services.
- **Rollback.** The [Cloud Run module](infra/modules/cloud-run/) separates
  the container template from routing. Rollback sends requests to the
  original revision while retaining the candidate for inspection.

The GKE defaults favor short sessions. A single zone and fixed worker
pool limit availability and capacity. Review [costs and operating limits](docs/google-cloud.md#scope-and-cost)
before creating compute.
