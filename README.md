# Kubernetes Delivery Platform

A starter kit for deploying HTTP services on **Google Kubernetes Engine (GKE) Autopilot**. Terraform provisions Google Cloud infrastructure. Argo CD uses App of Apps to coordinate network policy and application delivery. One Helm chart supports a stateless service and a Go API backed by PostgreSQL.

[Preview locally](#quick-start) · [Deploy to Google Cloud](docs/google-cloud.md) · [Bring your own service](docs/delivery.md#bring-your-own-service) · [Explore multi-cluster delivery](examples/fleet/)

## From source to a running service

The Go example uses two repositories. The [application repository](https://github.com/WarriorIcon/go-url-shortener) builds the image. This repository selects an immutable image digest, defines who can reach the service and controls when it rolls out.

```mermaid
flowchart TD
    A["GitHub · go-url-shortener"] --> B["GitHub Actions<br/>Build, scan and publish"]
    B --> C["GitHub Container Registry<br/>ghcr.io/warrioricon/go-url-shortener"]
    D["GitHub · kubernetes-delivery-platform<br/>Reviewed commit and image digest"] --> E["Argo CD · kdp-root<br/>App of Apps"]
    E --> F["network-policy<br/>Kustomize ingress rules"]
    E --> G["url-shortener<br/>Helm release settings"]
    F -->|Allow selected pods| H["GKE Autopilot<br/>Service, Deployment and autoscaler"]
    G -->|Reconcile| H
    C -->|Pull by SHA-256 digest| H
    H -->|PostgreSQL over TLS| I["PostgreSQL StatefulSet<br/>Persistent Disk"]
```

Publishing an image leaves the running service unchanged. The operator approves the desired release. Argo CD reconciles the Kubernetes resources, and Kubernetes replaces the pods as the new replicas become ready.

## Quick start

Render the Kubernetes resources and compare two releases on Linux or WSL. You need Bash, Git, GNU Make, Python 3.10+ with PyYAML, Helm 4 and kubectl. No cloud account is required.

```bash
git clone https://github.com/WarriorIcon/kubernetes-delivery-platform.git
cd kubernetes-delivery-platform
make preview
make compare
```

| Example | What changes between releases | Inspect locally |
| --- | --- | --- |
| [HTTP starter](deploy/applications/http-service/) | Switch between two versions of Google's `hello-app` by image digest. | `make compare` |
| [Go URL shortener](deploy/applications/url-shortener/) | Allow a second destination while keeping the same image and database. | `make compare WORKLOAD=url-shortener` |

## Run a dev environment

Complete the [one-time Google Cloud setup](docs/google-cloud.md#new-project) on a published revision. Live resources incur charges. Choose one workload per environment.

| Operation | Command |
| --- | --- |
| Provision GKE and deploy the HTTP starter | `make dev-up` |
| Or provision GKE with the Go API and PostgreSQL | `make dev-up WORKLOAD=url-shortener` |
| Inspect cloud resources and the running workload | `make dev-status` |
| Roll out the candidate or restore the base release | `make promote` · `make rollback` |
| Remove the workload, its data, the cluster and its network | `make dev-down` |

Terraform plans remain visible for approval. **Teardown deletes the example database and disk.** It preserves the project, budget, state bucket and GKE foundation for the next build. [Review the cleanup sequence](docs/google-cloud.md#retire-dev-compute).

## How the infrastructure fits together

```mermaid
flowchart TD
    Bootstrap["Terraform bootstrap<br/>GCP project, budget and versioned GCS state"]
    Bootstrap --> Foundation["GKE foundation<br/>Service APIs, node identity and IAM"]
    Foundation --> Network["Dedicated VPC<br/>Subnet, Cloud Router and Cloud NAT"]
    Network --> GKE["Regional GKE Autopilot<br/>Private nodes and DNS control plane access"]
    GKE --> Baseline["Kustomize<br/>Namespaces, accounts, quotas and default deny"]
    Baseline --> Argo["Helm installs Argo CD<br/>Register the root Application"]
    Bootstrap --> Run["Cloud Run · independent Terraform target<br/>IAM access and revision traffic splits"]
```

The [Cloud Run path](docs/cloud-run.md) deploys a stateless container independently of GKE. The [fleet examples](examples/fleet/) show how a central Argo CD installation can select registered clusters with ApplicationSet.

## Where to make a change

| Decision | Source |
| --- | --- |
| Project, budget or state | [Project inputs](infra/bootstrap/dev/terraform.tfvars.example) · [Budget](infra/bootstrap/dev/budget.tf) · [GCS bucket](infra/bootstrap/dev/state_bucket.tf) |
| APIs and identities | [APIs](infra/live/dev/foundation/apis.tf) · [Service accounts](infra/live/dev/foundation/service_accounts.tf) · [IAM](infra/live/dev/foundation/iam.tf) |
| Cluster and network | [GKE configuration](infra/live/dev/cluster/gke.tf) · [Cluster module](infra/modules/gke-cluster/gke_cluster.tf) · [VPC](infra/modules/network/vpc.tf) · [Subnets](infra/modules/network/subnets.tf) · [NAT](infra/modules/network/nat.tf) |
| Image, port, probes and environment | [HTTP values](deploy/applications/http-service/values.yaml) · [Go values](deploy/applications/url-shortener/values.yaml) |
| Rollout, routing and scaling | [Deployment](deploy/charts/http-service/templates/deployment.yaml) · [Service](deploy/charts/http-service/templates/service.yaml) · [HPA](deploy/charts/http-service/templates/hpa.yaml) |
| Namespace defaults | [Service accounts](deploy/kubernetes-baseline/namespaces/base/service-accounts.yaml) · [Quotas](deploy/kubernetes-baseline/namespaces/base/quota.yaml) · [Default deny](deploy/kubernetes-baseline/namespaces/base/default-deny.yaml) |
| Allowed traffic | [Shared ingress rule](deploy/kubernetes-baseline/network-policies/base/client-to-http.yaml) · [Workload rules](deploy/kubernetes-baseline/network-policies/overlays/) · [PostgreSQL access](deploy/kubernetes-baseline/network-policies/overlays/url-shortener/postgres.yaml) |
| Argo CD ownership | [Root Application](deploy/argocd/root-application.yaml) · [Child Applications](deploy/argocd/root/templates/applications.yaml) · [Delivery permissions](deploy/argocd/project.yaml) |
| Database and schema | [PostgreSQL](deploy/database/postgres.yaml) · [Migration Job](deploy/applications/url-shortener/migrate.yaml) |
| Operator workflow and CI | [Makefile](Makefile) · [Dev lifecycle](scripts/dev.sh) · [GitHub Actions validation](.github/workflows/validate.yml) |

[Observe a rollout](docs/delivery.md#watch-in-the-dashboard) · [Trace pod connectivity](docs/delivery.md#network-policies) · [Inspect scaling](docs/delivery.md#inspect-scaling) · [Run the tests](docs/delivery.md#verification-record)
