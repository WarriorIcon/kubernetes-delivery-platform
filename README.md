# Kubernetes Delivery Platform

Provision a Google Cloud environment with Terraform, then roll out an HTTP service on GKE through Argo CD. One Helm chart serves both a standalone API and an application backed by PostgreSQL. A separate Cloud Run deployment supports gradual traffic shifts without a cluster.

```mermaid
flowchart LR
    TF["Terraform<br/>Project · IAM · GCS state"] --> GKE["GKE<br/>Autopilot or Standard"]
    TF --> Run["Cloud Run<br/>Revision traffic split"]
    GKE -->|operator installs| CD["Argo CD"]
    Git["Reviewed Git commit"] --> CD
    CD -->|Helm| App["Deployment · Service · HPA"]
    CD -->|Kustomize| NP["Allowed pod traffic"]
    Registry["Registry"] -->|image digest| App
    App -. optional .-> PG["PostgreSQL<br/>StatefulSet · PVC"]
```

## Quick start

Preview the resources locally with Bash, Git, Make, Python 3.10+, PyYAML, Helm and kubectl. No cluster, cloud credentials or billing required.

```bash
git clone https://github.com/WarriorIcon/kubernetes-delivery-platform.git
cd kubernetes-delivery-platform
make preview
```

Look for a Deployment running as a non-root user, a ClusterIP Service, a CPU autoscaler and one ingress rule. The preview prints release A and checks B if present.

| Try next | What it verifies |
| --- | --- |
| `make preview WORKLOAD=url-shortener` | The same chart renders the [Go API](deploy/applications/url-shortener/values.yaml) with file-mounted credentials and a separate [PostgreSQL access policy](deploy/platform/overlays/url-shortener/postgres.yaml). |
| `make preview-bootstrap` | Terraform 1.11–1.x downloads providers and plans six resources with simulated inputs. |
| `make check` and `make chart-check` | Validate all five Terraform roots, render the application and network configuration, and check the pinned Argo CD chart and permissions. |

## Deploy on Google Cloud

[Start or resume a project](docs/google-cloud.md) and select a path. Live resources incur charges. Set a teardown time before provisioning.

| Path | Release and recovery |
| --- | --- |
| [Your HTTP service](docs/delivery.md#release-inputs) | Supply a pinned image, health endpoints and an ingress overlay. Add an optional candidate to rehearse rollback. |
| [Go URL shortener](docs/delivery.md#go-url-shortener) | Change application configuration while checking a persistent link across rollouts. The [application repository](https://github.com/WarriorIcon/go-url-shortener) publishes its image independently. |
| [Cloud Run](docs/cloud-run.md) | Shift traffic between immutable revisions, sample responses and return traffic to the original version. |

## Who controls what?

- **Terraform** creates the [cloud infrastructure](infra/live/dev/), namespaces and workload identities. Separate state lets you retire compute while keeping the project and versioned state bucket.
- **The operator** reviews plans, installs [namespace controls](deploy/platform/namespaces/) with Kustomize and installs Argo CD with Helm. PostgreSQL and schema migrations have a separate lifecycle.
- **Argo CD** pins a reviewed Git commit. The delivery project renders the [shared Helm chart](deploy/charts/http-service/). A separate project reconciles [Kustomize ingress exceptions](deploy/platform/overlays/). Changing an application release leaves the policy in place.
- **GitHub Actions** runs [validation and secret scanning](.github/workflows/validate.yml) without a Google Cloud identity. Deployment credentials and Terraform state stay outside public Git.

[Inspect the Argo CD dashboard](docs/delivery.md#watch-in-the-dashboard) · [Verify pod connectivity](docs/delivery.md#verify-connectivity) · [Review scaling](infra/live/dev/cluster/) · [Retire compute](docs/google-cloud.md#retire-dev-compute)

## Verification and scope

**Verified live** · Project creation, API registration, budget configuration, versioned storage and Terraform state migration to GCS followed by a clean plan. The [public image check](https://github.com/WarriorIcon/go-url-shortener/actions/runs/49844142004) passed.

**Verified locally** · Mock Terraform plans, chart rendering, network selectors, release guards and teardown checks. Live GKE and Cloud Run rollouts, recovery and disk cleanup remain to be verified.

This starter targets one HTTP workload per dedicated dev environment. GKE defaults to regional Autopilot with private nodes and an internal Service. Cloud Run requires IAM authentication on an internet-reachable endpoint. The optional database is a single disposable instance. Review identity, ingress, backups, availability, monitoring and cost limits before using client data.
