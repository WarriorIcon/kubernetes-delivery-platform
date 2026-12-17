# Kubernetes Delivery Platform

**Provision Google Cloud infrastructure with Terraform and deliver applications through Argo CD.** The default is a regional GKE Autopilot cluster with private nodes. Start with a stateless HTTP service or deploy a Go API backed by PostgreSQL. A separate Cloud Run path exercises traffic splitting without a cluster.

## Architecture

```mermaid
flowchart LR
    TF["Terraform<br/>Project · IAM · GCS state"] --> GKE["GKE<br/>Autopilot or Standard"]
    TF --> Run["Cloud Run<br/>Traffic splitting"]
    GKE -->|Helm| CD["Argo CD"]
    Git["Reviewed Git commit"] -->|Helm or Kustomize| CD
    CD -->|Reconcile| App["Deployment<br/>Service · HPA"]
    Registry["Container registry"] -->|Image digest| App
```

| Design decision | Operational effect |
| --- | --- |
| [Separate Terraform roots](infra/live/dev/) | Retire compute while keeping the project, IAM and versioned state bucket. |
| [Scoped delivery](deploy/argocd/) | Argo CD manages Deployments, Services and horizontal autoscalers in one workload namespace. The database runs separately. |
| [No cloud identity in CI](.github/workflows/validate.yml) | GitHub Actions validates the platform. An operator reviews plans and approves changes locally. |

## Quick start

On Linux or WSL, use Git, Bash and GNU Make. Choose a local preview. None requires cloud credentials, billing or a cluster.

```bash
git clone https://github.com/WarriorIcon/kubernetes-delivery-platform.git
cd kubernetes-delivery-platform
```

| Preview | Command | What to look for |
| --- | --- | --- |
| Stateless app · Helm | `helm template http-service deploy/http-service -n lab-dev` | A restricted Deployment, internal Service and CPU autoscaler |
| Stateful example · kubectl | `make preview` | The API release label and destination allowlist change while the image stays fixed |
| Infrastructure · Terraform 1.11–1.x | `make preview-bootstrap` | Six creates with mock providers and sample inputs |

The infrastructure preview downloads providers. Use `make chart-check` to verify the pinned Argo CD chart and rendered permissions. With the [GKE tools installed](docs/google-cloud.md#choose-a-target), run `make check` for the script tests and all five Terraform roots.

## Deploy on Google Cloud

[Start or resume a project](docs/google-cloud.md) and choose **one** path. Budget alerts do not cap spending. Set a teardown time before provisioning.

| Target | Release and rollback |
| --- | --- |
| [HTTP starter on GKE](docs/delivery.md#http-service) | Use a Helm chart to switch between two image digests. Adapt [values.yaml](deploy/http-service/values.yaml) and [release-b.yaml](deploy/http-service/release-b.yaml) for your service. |
| [Go API on GKE](docs/delivery.md#go-url-shortener) | Switch Kustomize overlays and verify that an existing PostgreSQL link still works. The [app repository](https://github.com/WarriorIcon/go-url-shortener) publishes the image to GHCR. |
| [Cloud Run](docs/cloud-run.md) | Shift 10%, 50% and 100% of traffic to a new revision of Google's `hello-app`, then return to the original revision. |

[Cluster modes and scaling](infra/live/dev/cluster/) · [Argo CD dashboard](docs/delivery.md#watch-in-the-dashboard) · [Retire compute](docs/google-cloud.md#retire-dev-compute)

## Verification and next steps

- **Live** — Created the dev project, three API registrations, budget and state bucket. Migrated Terraform state to GCS and verified a clean plan. The [public GHCR check](https://github.com/WarriorIcon/go-url-shortener/actions/runs/49844142004) passed.
- **Local** — [Calico isolation on kind](docs/results.md), Terraform plans with synthetic inputs, Helm rendering, Kustomize diffs and guarded release changes.
- **Next** — [Verify both GKE rollouts](docs/delivery.md#verification-record) and Cloud Run, measure failures and latency under load, and confirm teardown against cloud inventory.

This starter targets a dedicated dev project. The default Services are internal. A regional control plane does not make the single PostgreSQL instance highly available. Before using client data, design the access boundary, backup and restore process, workload identity, monitoring and capacity limits for that service.
