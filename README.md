# Kubernetes Delivery Platform

Deploy HTTP services to a dedicated **GKE Autopilot** cluster. Terraform provisions Google Cloud infrastructure, Helm installs Argo CD, and one parent Application deploys the services and their network policies. Start with a stateless service, add the [Go URL shortener](https://github.com/WarriorIcon/go-url-shortener) with PostgreSQL, or bring your own image.

[Preview locally](#quick-start) · [Deploy on GKE](docs/google-cloud.md) · [Add a service](docs/delivery.md#bring-your-own-service) · [Promote an image](docs/promotion.md) · [Use Cloud Run](docs/cloud-run.md)

```mermaid
flowchart LR
    TF["Terraform"] --> VPC["Google Cloud<br/>VPC + Cloud NAT"]
    VPC --> GKE["GKE Autopilot"]
    GKE --> Helm["Helm installs Argo CD"]
    Git["Platform repository<br/>Pinned Git commit"] --> Root["Argo CD<br/>kdp-root"]
    Helm --> Root
    Root --> Policies["Kustomize<br/>NetworkPolicies"]
    Root --> Apps["Helm chart<br/>HTTP services"]
    Apps --> Pods["Ready pods"]
    Policies -->|Control ingress| Pods
```

## Quick start

Preview the exact manifests on Linux or WSL with Git, Bash, GNU Make, Helm 4, kubectl and Python 3.10+ with PyYAML. These commands work without cloud credentials.

```bash
git clone https://github.com/WarriorIcon/kubernetes-delivery-platform.git
cd kubernetes-delivery-platform
make preview
make compare
make tree WORKLOAD=url-shortener EXTRA_APPS=http-service
```

- **preview** renders a Service, Deployment, autoscaler and ingress rules. It checks resource requests against namespace quota before provisioning.
- **compare** shows the change from release A to B. The stateless example changes the image digest.
- **tree** renders the Argo CD children. The example above shows two services with separate ingress policies.

## Run a dev environment

Complete [one-time project setup](docs/google-cloud.md#new-project) with a private `terraform.tfvars` and `make dev-bootstrap`. The live workflow uses a published commit. **Compute, networking and storage can incur charges.**

| Goal | Command |
| --- | --- |
| Create the cluster and deploy the HTTP starter | `make dev-up` |
| Or start both services with disposable PostgreSQL | `make dev-up WORKLOAD=url-shortener EXTRA_APPS=http-service` |
| See the cluster, Applications and pods | `make dev-status` |
| Roll out B on the primary service, then restore A | `make promote` then `make rollback` |
| Reconnect from another checkout | [`make dev-recover`](docs/google-cloud.md#reconnect-after-an-interruption) with the original selection |
| Remove the services, database disk, cluster and VPC | `make dev-down` |

Review the Terraform plans and approve the target project before applying. The workflow connects to GKE, applies namespace controls, installs Argo CD, waits for ingress rules and checks the rollout. The [teardown](docs/google-cloud.md#retire-dev-compute) retains the project, budget, foundation and state bucket for reuse.

## From a container image to a deployment

```mermaid
flowchart TD
    App["Go URL shortener repository"] --> CI["GitHub Actions<br/>Build, test and scan"]
    CI --> GHCR["GitHub Container Registry<br/>ghcr.io/warrioricon/go-url-shortener"]
    GHCR --> Verify["Anonymous pull and acceptance test"]
    Verify -->|Opt-in promotion| PR["Platform repository<br/>Dev digest pull request"]
    PR -->|Merge| File["dev-image.yaml"]
    File --> Set["Argo CD ApplicationSet"]
    Set --> API["URL shortener Deployment"]
    GHCR -->|Pull by digest| API
    API -->|TLS| DB["PostgreSQL StatefulSet<br/>Persistent Disk"]
    File -.->|Separate approval| Prod["Production digest proposal"]
```

The default deployment pins the chart, configuration and images. [Enable image tracking](docs/promotion.md) to let the Go service follow a reviewed dev digest while the chart and permissions stay pinned. Production promotion opens a separate PR. GitHub Actions has no credentials for Google Cloud.

## Where to make a change

| Change | Start here |
| --- | --- |
| Deploy your container | [Service values](deploy/applications/http-service/values.yaml) and [allowed callers](deploy/kubernetes-baseline/network-policies/overlays/http-service/) |
| Change rollout or scaling | [Rolling update and probes](deploy/charts/http-service/templates/deployment.yaml) · [HPA](deploy/charts/http-service/templates/hpa.yaml) |
| Understand App of Apps | [Parent](deploy/argocd/root-application.yaml) · [Children](deploy/argocd/root/templates/applications.yaml) · [Service template](deploy/argocd/root/templates/_service.tpl) |
| Set security boundaries | [Namespace baseline](deploy/kubernetes-baseline/namespaces/) · [Argo CD projects and access](deploy/argocd/) |
| Find the database | [PostgreSQL](deploy/database/postgres.yaml) · [Schema initialization](deploy/applications/url-shortener/migrate.yaml) |
| Configure Google Cloud | [Project and state](infra/bootstrap/dev/) · [APIs and IAM](infra/live/dev/foundation/) · [GKE](infra/live/dev/cluster/gke.tf) · [Network](infra/modules/network/) |
| Follow a command | [Makefile](Makefile) · [Dev lifecycle](scripts/dev.sh) · [CI checks](.github/workflows/validate.yml) |

[Deployment and rollback](docs/delivery.md) · [Canary and blue-green examples](examples/rollouts/) · [Multi-cluster examples](examples/fleet/) · [Verification record](docs/delivery.md#verification-record)
