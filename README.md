# Kubernetes Delivery Platform

Provision **GKE Autopilot** with Terraform and deploy HTTP applications through **Argo CD**. Start with [Hello World](applications/hello-world/dev/), run the [Go URL shortener](https://github.com/WarriorIcon/go-url-shortener) with PostgreSQL, or [bring your own application](docs/delivery.md#bring-your-own-service).

[Preview locally](#quick-start) · [Run on GKE](#run-a-dev-environment) · [Promote an image](#promote-an-image) · [Try Cloud Run](docs/cloud-run.md)

```mermaid
flowchart TD
    TF["Terraform · Google Cloud"] --> GKE["GKE Autopilot · VPC and Cloud NAT"]
    GKE --> Install["Helm installs Argo CD"]
    Install --> Root["kdp-root · App of Apps"]
    Git["Platform repository<br/>Reviewed Git commit"] --> Root
    Root --> Net["Network policies<br/>Kustomize"]
    Root --> App["Application per service<br/>Helm · http-application"]
    Settings["dev/values.yaml · settings<br/>dev/image.yaml · version"] --> App
    App --> Objects["Deployment · Service · HPA"]
    Objects --> Pods["Application pods"]
    Net -->|Allow selected callers| Pods
```

## Find the right file

Start in `applications/<app>/dev/`. Each application has two inputs to the same [Helm chart](helm/charts/http-application/).

| Application | Which version runs? | How does it run? |
| --- | --- | --- |
| Hello World | [image.yaml](applications/hello-world/dev/image.yaml) | [values.yaml](applications/hello-world/dev/values.yaml) |
| URL shortener | [image.yaml](applications/url-shortener/dev/image.yaml) | [values.yaml](applications/url-shortener/dev/values.yaml) |

- [Argo CD bootstrap](argocd/bootstrap/) registers the [parent chart](helm/charts/app-of-apps/). Its [child Application](helm/charts/app-of-apps/templates/service-application.yaml) pairs the settings and image at one Git commit.
- [Kubernetes baseline](kubernetes-baseline/) sets namespace boundaries. A Kustomize overlay adapts a [shared policy](kubernetes-baseline/network-policies/base/client-to-http.yaml) for one app. The [URL shortener overlay](kubernetes-baseline/network-policies/overlays/url-shortener/) also permits PostgreSQL traffic.
- [Chart defaults](helm/charts/http-application/values.yaml) set CPU and memory. Override `resources` in the app’s `values.yaml`. The [autoscaler](helm/charts/http-application/templates/hpa.yaml) controls replicas and the [Deployment](helm/charts/http-application/templates/deployment.yaml) sets the rolling update strategy.
- [Terraform](infra/) manages the [project and state](infra/bootstrap/dev/), [APIs and IAM](infra/live/dev/foundation/), [network](infra/modules/network/) and [cluster](infra/live/dev/cluster/gke.tf).

## Quick start

Preview the Kubernetes resources on Linux or WSL with Git, Bash, GNU Make, Helm 4, kubectl and Python 3.10+ with PyYAML. No cloud credentials are required.

```bash
git clone https://github.com/WarriorIcon/kubernetes-delivery-platform.git
cd kubernetes-delivery-platform
make preview
make tree WORKLOAD=url-shortener EXTRA_APPS=hello-world
```

`make preview` renders Hello World and its network policy and checks namespace capacity. `make tree` shows the Argo CD resources for the selected apps. [Follow the rendered Hello World release](docs/delivery.md#read-a-hello-world-release).

## Run a dev environment

Complete [one-time project setup](docs/google-cloud.md#new-project) with a private `terraform.tfvars` and `make dev-bootstrap`. Use a clean, published commit for deployment. **Compute, networking and storage can incur charges.**

| Goal | Command |
| --- | --- |
| Create the cluster and deploy Hello World | `make dev-up` |
| Or deploy both services with disposable PostgreSQL | `make dev-up WORKLOAD=url-shortener EXTRA_APPS=hello-world` |
| Check the cluster, Applications and pods | `make dev-status` |
| Reconnect after an interruption | [`make dev-recover`](docs/google-cloud.md#reconnect-after-an-interruption) with the original selection |
| Retire workloads, database disk, cluster and VPC | `make dev-down` |

Review each Terraform plan before approval. [Dev setup](scripts/dev.sh) connects to GKE, installs namespace controls and Argo CD, checks network policies and verifies the rollout. For the URL shortener, it asks before initializing [PostgreSQL](kubernetes-baseline/databases/postgres.yaml). [Teardown](docs/google-cloud.md#retire-dev-compute) retains the project, budget, foundation and state bucket.

## Promote an image

Each `image.yaml` records an immutable image digest. By default, Argo CD uses the commit selected at installation. To let the running URL shortener follow reviewed image changes on `main`, [enable image tracking](docs/promotion.md) and start with `make dev-up WORKLOAD=url-shortener TRACK_DEV=true`.

```mermaid
flowchart TD
    Go["Go URL shortener · GitHub Actions"] --> GHCR["GitHub Container Registry<br/>ghcr.io/warrioricon/go-url-shortener"]
    GHCR --> Verify["verify-public · pull, test and scan"]
    Verify -->|Opt-in workflow| PR["Platform pull request<br/>Update dev/image.yaml"]
    PR -->|Merge| Dev["Dev digest on main"]
    Dev --> Set["Argo CD ApplicationSet<br/>Image tracking enabled"]
    Set --> App["Argo CD Application"]
    App --> Workload["URL shortener · rolling update"]
    GHCR -->|Pull by digest| Workload
    Dev -.->|Separate approval| Prod["prod/image.yaml<br/>Production proposal only"]
```

The [ApplicationSet](helm/charts/app-of-apps/templates/dev-image-applicationset.yaml) follows only the image digest in the approved repository. The chart, settings, permissions and [database migration](applications/url-shortener/dev/migrate.yaml) stay pinned to the installation commit. GitHub Actions has no Google Cloud credentials.

To roll back a tracked image, [revert the promotion PR](docs/promotion.md#roll-back-a-tracked-image) and verify the running digest. A [production proposal](applications/url-shortener/prod/image.yaml) records the tested digest for review. This starter kit provisions dev only.

## Examples

- [Release A → B → A](docs/delivery.md#optional-ab-exercise) uses [example overrides](examples/release-a-b/) with a pinned deployment. `make compare` previews the change. `make promote` and `make rollback` switch between these examples within dev.
- [Canary and blue-green](examples/rollouts/) preview Argo Rollouts locally.
- [Fleet examples](examples/fleet/) show App of Apps and ApplicationSet patterns across clusters.

[Make targets](Makefile) · [CI checks](.github/workflows/validate.yml) · [Verification record](docs/delivery.md#verification-record)
