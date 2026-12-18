# Kubernetes Delivery Platform

Deploy HTTP applications to **GKE Autopilot** with Terraform, Helm and Argo CD. Start with [Hello World](deploy/applications/hello-world/dev/), run the [Go URL shortener](https://github.com/WarriorIcon/go-url-shortener) with PostgreSQL, or [bring your own service](docs/delivery.md#bring-your-own-service).

[Follow a release](docs/delivery.md#read-a-hello-world-release) · [Preview locally](#quick-start) · [Deploy on GKE](docs/google-cloud.md) · [Use Cloud Run](docs/cloud-run.md)

```mermaid
flowchart TD
    TF["Terraform · Google Cloud"] --> GKE["GKE Autopilot · VPC and Cloud NAT"]
    GKE --> Install["Helm installs Argo CD"]
    Install --> Root["kdp-root · App of Apps"]
    Git["Platform repository<br/>Pinned commit"] --> Root
    Root --> Net["Network Application<br/>Kustomize"]
    Root --> App["Argo CD Application<br/>Helm · http-application"]
    Values["Per-app settings<br/>dev/values.yaml"] --> App
    Net --> Rules["NetworkPolicies"]
    App --> Workload["Deployment · Service · HPA"]
    Rules -->|Allow selected callers| Pods["Application pods"]
    Workload --> Pods
```

## Find the right file

Start in `deploy/applications/<app>/dev/`. The [app-of-apps chart](deploy/helm/charts/app-of-apps/) registers the selected applications with Argo CD. Both examples use the [http-application chart](deploy/helm/charts/http-application/) to render a Deployment, Service and autoscaler.

| Decision | Where to look |
| --- | --- |
| Pinned image, port and health checks | [Hello World values](deploy/applications/hello-world/dev/values.yaml) · [URL shortener values](deploy/applications/url-shortener/dev/values.yaml) |
| CPU and memory | [Chart defaults](deploy/helm/charts/http-application/values.yaml) · Override `resources` in one app’s values |
| Replica count and CPU target | [Horizontal Pod Autoscaler](deploy/helm/charts/http-application/templates/hpa.yaml) |
| Deployment strategy | [Rolling update](deploy/helm/charts/http-application/templates/deployment.yaml) is the dev default. [Canary](examples/rollouts/canary/kustomization.yaml) and [blue-green](examples/rollouts/blue-green/kustomization.yaml) are [Argo Rollouts previews](examples/rollouts/). |
| Allowed callers | [Shared network policy](deploy/kubernetes-baseline/network-policies/base/client-to-http.yaml) · [App-specific overlays](deploy/kubernetes-baseline/network-policies/overlays/) |
| Service registration | [Argo CD parent](deploy/argocd/bootstrap/root-application.yaml.in) · [Service Application](deploy/helm/charts/app-of-apps/templates/service-application.yaml) |
| Release A → B → A in dev | [Hello World release B](deploy/applications/hello-world/dev/release-b.yaml) · [Release procedure](docs/delivery.md#promote-and-roll-back) |
| Google Cloud infrastructure | [Project and state](infra/bootstrap/dev/) · [APIs and IAM](infra/live/dev/foundation/) · [GKE](infra/live/dev/cluster/gke.tf) · [Network](infra/modules/network/) |

A Kustomize **overlay** adapts a shared base. [Hello World](deploy/kubernetes-baseline/network-policies/overlays/hello-world/kustomization.yaml) selects its pods for the shared ingress rule. The [URL shortener](deploy/kubernetes-baseline/network-policies/overlays/url-shortener/kustomization.yaml) also adds PostgreSQL access.

## Quick start

Preview the workload manifests on Linux or WSL with Git, Bash, GNU Make, Helm 4, kubectl and Python 3.10+ with PyYAML. These commands work without cloud credentials.

```bash
git clone https://github.com/WarriorIcon/kubernetes-delivery-platform.git
cd kubernetes-delivery-platform
make preview
make compare
make tree WORKLOAD=url-shortener EXTRA_APPS=hello-world
```

- **preview** renders a Service, Deployment, autoscaler and ingress rules. It checks resource requests against namespace quota before provisioning.
- **compare** shows the change from release A to B. Hello World changes the image digest. The Go example changes an allowed origin.
- **tree** renders the Argo CD children. The example above shows two services with separate ingress policies.

## Run a dev environment

Complete [one-time project setup](docs/google-cloud.md#new-project) with a private `terraform.tfvars` and `make dev-bootstrap`. The live workflow uses a published commit. **Compute, networking and storage can incur charges.**

| Goal | Command |
| --- | --- |
| Create the cluster and deploy Hello World | `make dev-up` |
| Or start both services with disposable PostgreSQL | `make dev-up WORKLOAD=url-shortener EXTRA_APPS=hello-world` |
| See the cluster, Applications and pods | `make dev-status` |
| Roll out B on the primary service, then restore A | `make promote` then `make rollback` |
| Reconnect from another checkout | [`make dev-recover`](docs/google-cloud.md#reconnect-after-an-interruption) with the original selection |
| Remove the services, database disk, cluster and VPC | `make dev-down` |

Review the Terraform plans and approve the target project before applying. The workflow connects to GKE, applies namespace controls, installs Argo CD, waits for ingress rules and checks the rollout. The [teardown](docs/google-cloud.md#retire-dev-compute) retains the project, budget, foundation and state bucket for reuse.

## Optional image promotion

```mermaid
flowchart TD
    App["Go URL shortener repository"] --> CI["GitHub Actions<br/>Build, test and scan"]
    CI --> GHCR["GitHub Container Registry<br/>ghcr.io/warrioricon/go-url-shortener"]
    GHCR --> Verify["Anonymous pull and acceptance test"]
    Verify -->|Opt-in promotion| PR["Platform repository<br/>Dev digest pull request"]
    PR -->|Merge| File["dev/image.yaml"]
    File --> Set["Argo CD ApplicationSet"]
    Set --> Child["Argo CD Application"] --> API["URL shortener Deployment"]
    GHCR -->|Pull by digest| API
    API -->|TLS| DB["PostgreSQL StatefulSet<br/>Persistent Disk"]
    File -.->|Separate PR| Prod["prod/image.yaml<br/>Digest proposal only"]
```

By default the URL shortener uses the image in [dev/values.yaml](deploy/applications/url-shortener/dev/values.yaml) at the pinned commit. With [image tracking](docs/promotion.md) enabled, Argo CD overrides only the image from [dev/image.yaml](deploy/applications/url-shortener/dev/image.yaml) on `main`. A separate PR can copy the tested digest to [prod/image.yaml](deploy/applications/url-shortener/prod/image.yaml). Only dev has a cluster. GitHub Actions has no credentials for Google Cloud.

[Make targets](Makefile) · [Dev lifecycle](scripts/dev.sh) · [CI checks](.github/workflows/validate.yml) · [Multi-cluster examples](examples/fleet/) · [Verification record](docs/delivery.md#verification-record)
