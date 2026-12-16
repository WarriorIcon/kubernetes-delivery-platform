# Kubernetes Delivery Platform

Provision Google Kubernetes Engine (GKE) with Terraform and deliver a Go service through Argo CD. The demo changes which destinations a URL shortener accepts, then rolls back while a client checks the same PostgreSQL-backed link and measures failures and p95 latency.

## Quick start

Preview the rollout locally with Git, GNU Make and kubectl on Linux or WSL. No account or cluster required.

```bash
git clone https://github.com/WarriorIcon/kubernetes-delivery-platform.git
cd kubernetes-delivery-platform
make preview
```

The diff shows two changes in the pod template, a release label and an allowlist. [Release B](deploy/shortener/b/) adds `https://example.org` to the allowed destinations. Returning to [A](deploy/shortener/a/) removes it. The preview renders YAML. The live test checks these HTTP responses.

| Request | A | B | Restored A |
| --- | --- | --- | --- |
| Create a link to example.org | 422 | 201 | 422 |
| Follow the original example.com link | 307 | 307 | 307 |

### Preview the infrastructure

With Terraform 1.11–1.x installed, run `make preview-bootstrap`. It prints a six-resource plan using synthetic inputs and mocked Google providers. Provider downloads require network access. No credentials, billing account or GCS bucket are needed.

## Run on Google Cloud

1. **Verify the release.** Run `make release-ready` from the published commit. It checks the public manifests, [GHCR image](https://github.com/WarriorIcon/go-url-shortener/pkgs/container/go-url-shortener) and the rendered Helm chart before you pay for compute.
2. **[Provision GKE](docs/google-cloud.md).** Edit one ignored `terraform.tfvars` in this checkout. Review each Terraform plan before applying it.
3. **[Deploy, promote and roll back](docs/delivery.md).** Install Argo CD with Helm via `make argo-install`. Change the Application's overlay with kubectl and watch the probe.
4. **[Retire compute](docs/google-cloud.md#retire-dev-compute).** Reserve time for cleanup. Budget alerts do not cap charges. The project, budget, foundation and state bucket remain.

**Tools for GKE.** Bash, Python 3.10+, PyYAML, OpenSSL, Helm 4, Terraform 1.11–1.x, Google Cloud CLI, the [GKE auth plugin](https://docs.cloud.google.com/kubernetes-engine/docs/how-to/cluster-access-for-kubectl) and kubectl 1.36. Use `make check` for the local tests and `make chart-check` to inspect the pinned chart without a cluster.

## How delivery works

```mermaid
flowchart LR
    App["Go URL Shortener"] -->|GitHub Actions| Image["GHCR"]
    Git["Platform commit"] -->|Kustomize overlay| CD["Argo CD on GKE"]
    CD -->|Deployment and Service| API["Two API pods"]
    Image -->|Pinned digest| API
    API -->|TLS| DB["PostgreSQL · 10 GiB claim"]
    Probe["In-cluster probe"] -->|Service DNS| API
```

The [app repository](https://github.com/WarriorIcon/go-url-shortener) builds the image. The [Argo CD Application](deploy/argocd/application.yaml) pins a platform commit and image digest for both releases. Kubernetes rolls the new configuration with one surge pod and zero planned unavailable replicas. This single-zone example has one database replica. [Verification status](docs/delivery.md#verification-record) covers what has been tested.

| Where to look | What it controls |
| --- | --- |
| [Bootstrap](infra/bootstrap/dev/) | Project, billing, budget and versioned GCS state bucket |
| [Dev infrastructure](infra/live/dev/) | Separate state for foundation, [GKE and networking](infra/live/dev/cluster/), cluster policies and Cloud Run |
| [Argo CD](deploy/argocd/) | Helm values, namespace permissions, AppProject and Application |
| [Workload](deploy/shortener/) | Kustomize base and release overlays |

GitHub Actions validates this repository without Google Cloud access. The operator authenticates locally. Keep plans, state and personal inputs out of Git.

**Other paths** · [Cloud Run traffic splitting with hello-app](docs/cloud-run.md) · [Local kind cluster](docs/local-cluster.md) · [Calico policies](docs/network-policy.md) · [Local results](docs/results.md)
