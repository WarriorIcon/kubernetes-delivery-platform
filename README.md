# Kubernetes Delivery Platform

Deploy a Go URL shortener to Google Kubernetes Engine (GKE). Change which
destinations it accepts, then roll back while a client keeps checking the
same PostgreSQL-backed link.

Terraform provisions Google Cloud. Argo CD reads a pinned Git commit and
reconciles the API Deployment and Service. The operator controls promotion
with `kubectl`. GitHub Actions validates the platform without cloud credentials.

## Quick start

With Git, GNU Make and kubectl on Linux or WSL, compare the two releases
without a cluster, Docker or a cloud account.

```bash
git clone https://github.com/WarriorIcon/kubernetes-delivery-platform.git
cd kubernetes-delivery-platform
kubectl kustomize deploy/shortener/a
make preview
```

The kubectl command renders a Deployment and a Service from
the [base](deploy/shortener/base/) and [overlay A](deploy/shortener/a/).
The preview compares that YAML with [overlay B](deploy/shortener/b/).
Look for a new pod label and an extra destination in `ALLOWED_ORIGINS`.
Both renders use a placeholder until you supply a verified image digest.

| Expected behavior | A | B | A restored |
| --- | --- | --- | --- |
| Create a link to example.org | 422 | 201 | 422 |
| Follow the original example.com link | 307 | 307 | 307 |

## Run it

| Goal | Guide |
| --- | --- |
| Deploy the shortener to GKE and observe a rollback | [Prepare the image, provision, install Argo CD and roll out](docs/delivery.md) |
| Review the infrastructure and teardown order | [Five Terraform roots and private state](docs/google-cloud.md) |
| Compare revision traffic splitting without GKE | [Cloud Run with two hello-app versions](docs/cloud-run.md) |
| Test pod isolation on a local three-node cluster | [kind setup](docs/local-cluster.md) · [Calico policies](docs/network-policy.md) · [Results](docs/results.md) |

For offline tests, install Python 3.10+, PyYAML, OpenSSL and Terraform
`>= 1.11, < 2.0` (tested with 1.17.3). Run `make check`. Provider downloads
need network access. Tests use mock providers and never initialize live state.

For a live GKE run, install the Google Cloud CLI and the
[GKE authentication plugin](https://docs.cloud.google.com/kubernetes-engine/docs/how-to/cluster-access-for-kubectl)
before provisioning. Use kubectl 1.36 for the rollout checks.

## How a release reaches GKE

```mermaid
flowchart LR
    App["Go URL Shortener"] -->|GitHub Actions| Image["GHCR image"]
    Git["Platform Git commit"] -->|Kustomize| CD["Argo CD on GKE"]
    CD -->|Deployment and Service| API["Two API pods"]
    Image -->|Digest| API
    API -->|TLS| DB["PostgreSQL · 10 GiB claim"]
    Probe["In-cluster client"] -->|Service DNS| API
```

The [application repository](https://github.com/WarriorIcon/go-url-shortener)
owns the binary. GKE needs a public Linux amd64 image digest. No second
checkout is needed. The [Application](deploy/argocd/application.yaml)
selects an overlay. A path change triggers a rolling configuration update
with one surge pod and zero planned unavailable replicas. Argo CD keeps
the selected version in sync. The [probe](deploy/probe/client.py) measures
failures and latency during both transitions.

**Scope.** This single-zone example uses one database replica. It has no
database failover or uptime guarantee. [Verification status](docs/delivery.md#verification-record)
separates local evidence from the pending public image and live GKE run.

**Cost and access.** Both cloud paths use a new standalone, billable Google
Cloud project. Keep credentials, variables, plans and state outside Git.
Review each Terraform plan privately. [Retire GKE](docs/google-cloud.md#retire-dev-compute)
and [Cloud Run](docs/cloud-run.md#retire-cloud-run) separately. The project,
state bucket, budget and any GKE foundation remain until explicitly retired.
