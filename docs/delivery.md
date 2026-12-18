# Deploy and roll back on GKE

## Read a Hello World release

Open [values.yaml](../applications/hello-world/dev/values.yaml) for settings such as the port and health paths. Open [image.yaml](../applications/hello-world/dev/image.yaml) for the exact container image. The [service Application template](../helm/charts/app-of-apps/templates/service-application.yaml) tells Argo CD to pass both files to Helm. Here’s the relevant part of the rendered Application.

```yaml
kind: Application
metadata:
  name: hello-world
  namespace: argocd
spec:
  project: delivery
  source:
    path: helm/charts/http-application
    helm:
      valueFiles:
        - ../../../applications/hello-world/dev/values.yaml
        - ../../../applications/hello-world/dev/image.yaml
  destination:
    namespace: app-dev
```

- **Who manages it?** The Application lives in `argocd`. Its [delivery project](../argocd/projects/delivery.yaml) limits which resources it can deploy in `app-dev`.
- **What runs?** The [HTTP chart](../helm/charts/http-application/) loads both files relative to the chart directory. It requires an explicit image. Argo CD renders the templates and syncs the resulting Kubernetes objects.
- **Which version runs?** By default Argo CD reads both files from the installation commit. With [image tracking](promotion.md), only the primary app’s image can advance on `main`.

```mermaid
flowchart TD
    Root["kdp-root · Argo CD Application"] --> Net["network-policy · Kustomize"]
    Root --> App["hello-world · Helm"]
    Net --> Policy["NetworkPolicies · permitted callers"]
    App --> Svc["Service · internal port 8080"]
    App --> Deploy["Deployment · rolling updates"]
    App --> HPA["Horizontal Pod Autoscaler · 2 to 3 replicas"]
    HPA -->|Sets replica count| Deploy
    Deploy --> RS["ReplicaSet"] --> Pods["Ready pods"]
    Svc -->|Routes requests| Pods
```

## Run a release

[Choose a target](google-cloud.md#choose-a-target). Use `make dev-up` for Hello World or `make dev-up WORKLOAD=url-shortener` for the Go API. Both install Argo CD and register one parent. Add `EXTRA_APPS=hello-world` to the Go command to run both services.

To deploy new images through Git, choose `make dev-up WORKLOAD=url-shortener TRACK_DEV=true` at installation. Keep the installation checkout at its original commit through teardown. Review promotion PRs separately.

| Action | Command | What to look for |
| --- | --- | --- |
| Inspect the running release | `make dev-status` | Ready Deployments, active autoscalers and, for tracked releases, the expected digest |
| [Remove dev compute](google-cloud.md#retire-dev-compute) | `make dev-down` | Permanent removal of the workload, any example data, cluster and network |

### Install Argo CD

1. [Release preparation](../scripts/release.py) fills the [parent Application](../argocd/bootstrap/root-application.yaml.in) with the repository URL and checked-out Git commit. The installer reads the generated `root.yaml`. No hand edits are needed. Choose a published commit you trust.
2. The [installer](../scripts/install-argo.sh) applies the [namespace baseline](../kubernetes-baseline/namespaces/) and installs Argo CD using [these Helm settings](../argocd/bootstrap/argo-cd-values.yaml). [AppProjects](../argocd/projects/) restrict Argo CD. [Kubernetes roles](../argocd/rbac/) restrict API access.
3. The parent `kdp-root` renders the [App of Apps chart](../helm/charts/app-of-apps/). Initially it registers only [network Applications](../helm/charts/app-of-apps/templates/network-application.yaml). The primary gets `network-policy` and each additional service gets `net-<name>`.

### Deploy A

Once ingress rules and any database are ready, `make dev-up` calls [`make deploy`](../Makefile) to select phase `a` on the parent. For each pinned app, the parent creates a [service Application](../helm/charts/app-of-apps/templates/service-application.yaml). In tracking mode an [ApplicationSet](../helm/charts/app-of-apps/templates/dev-image-applicationset.yaml) generates the primary app’s Application. The deployment checks sync, health, active autoscaling and at least two available replicas.

<details>
<summary>Resume a recovered cluster</summary>

After recovering a bare cluster, run `make release-ready` with the same options before `make argo-install`. For a stateless service follow with `make deploy`. For the Go example, first review the database manifests below and run `source scripts/cluster.sh && python3 scripts/database.py bootstrap` only on an empty installation. An existing Argo CD installation needs inspection before resuming.

</details>

### Promote and roll back

For [tracked releases](promotion.md), merge a platform PR that changes only [the URL shortener’s dev image](../applications/url-shortener/dev/image.yaml). The ApplicationSet reads the digest on `main` and supplies it as a Helm parameter. The chart, settings and permissions stay pinned. Check `make dev-status` and test a request. To roll back, [revert the promotion PR](promotion.md#roll-back-a-tracked-image). A default pinned installation stays on its original commit when a PR merges.

The [rolling update](../helm/charts/http-application/templates/deployment.yaml) permits one extra pod and zero unavailable replicas. Kubernetes waits for readiness before retiring old pods. Argo CD can reverse a manual `kubectl rollout undo` during reconciliation. See [canary and blue-green](../examples/rollouts/) for local previews. A live switch requires the Argo Rollouts controller and a Rollout resource.

### Optional A/B exercise

Use a pinned installation for this exercise. Both releases use the same Git commit. A loads `values.yaml` and `image.yaml`. B adds one override from [examples/release-a-b](../examples/release-a-b/) for the primary app. [Release preparation](../scripts/release.py) builds guarded patches to change the parent’s phase. The children keep auto-sync and self-healing enabled. Restrict changes to the parent, its source and the Argo CD namespace to trusted administrators.

| Action | Command | Effect |
| --- | --- | --- |
| Preview locally | `make compare` or `make compare WORKLOAD=url-shortener` | [Hello World](../examples/release-a-b/hello-world/release-b.yaml) changes the image. [Go](../examples/release-a-b/url-shortener/release-b.yaml) changes the allowed origins. |
| Switch to B | `make promote` | A new ReplicaSet takes traffic as its pods become ready. |
| Restore A | `make rollback` | Helm drops the override and restores the pinned configuration. |

Tracking disables the A/B commands. If B fails, inspect the workload and events. Wait for active sync to finish. When B is selected, `make rollback` can restore A even if B never became healthy. Stop on a rejected patch and compare the actual parent with the prepared release.

## Watch in the dashboard

Open this optional tunnel in a dedicated terminal. It serves only your local machine.

```bash
source scripts/cluster.sh && kdev -n argocd port-forward --address=127.0.0.1 svc/argocd-server 8443:443
```

Visit `https://127.0.0.1:8443`. Follow the [initial login procedure](https://argo-cd.readthedocs.io/en/release-3.6/getting_started/) privately. Rotate the admin password, verify a fresh sign-in and remove the initial admin Secret.

Open **Applications → kdp-root**. Select the workload child. Its Service (`svc`), Deployment (`deploy`) and autoscaler (`hpa`) share the workload name. Check the image parameter for tracked releases or the values files for the A/B exercise. Watch pod readiness during rollout. Expect **Synced** and **Healthy** after convergence. Check the actual application response too. When finished, stop the tunnel with Ctrl+C.

## Inspect an existing deployment

<details>
<summary>Read the live tree and check the HTTP response</summary>

[cluster.sh](../scripts/cluster.sh) defines `kdev`, a kubectl shortcut bound to the verified cluster. Check the Applications, underlying replicas and release values in the same terminal.

```bash
source scripts/cluster.sh &&
  kdev -n argocd get applications.argoproj.io &&
  kdev -n app-dev get deploy,rs,pods,svc,hpa &&
  kdev -n argocd get "$app" -o jsonpath='{.spec.source.helm.valueFiles}{"\n"}'
```

If installation stops, inspect `kdev -n argocd get deploy,sts,svc,pods` and `kdev -n argocd describe application kdp-root`. Compare the live objects with `make chart-template` and the files in `$argo`. The installer creates resources once. Avoid repeating completed steps or adopting an existing workload.

For Hello World, forward `svc/hello-world` in `app-dev` to `127.0.0.1` on port 8085 using the same pattern as above with `8085:8080`. Run `curl -fsS http://127.0.0.1:8085/` from a second terminal. Reconnect after each rollout. During the bundled A/B exercise, expect versions 1.0.0, 2.0.0 and 1.0.0.

</details>

## Go URL shortener

The [PostgreSQL Service and StatefulSet](../kubernetes-baseline/databases/postgres.yaml) run in `data-dev`. The StatefulSet attaches a 10 GiB persistent disk to a single database pod. The [migration Job](../applications/url-shortener/dev/migrate.yaml) creates the tables and permissions an empty database needs. The Job uses the [image digest](../applications/url-shortener/dev/image.yaml) from the installation commit, even in tracking mode. The API uses a separate runtime identity and connects over TLS. [Database setup](../scripts/database.py) runs once during bootstrap. A rollback leaves database changes in place. This disposable database has no failover or backup service.

<details>
<summary>Optional A/B exercise · Verify a stored link across both releases</summary>

Use one terminal through teardown. Keep the client IDs privately if you close the shell. Teardown requires both IDs to remove the temporary client.

```bash
source scripts/cluster.sh && test "$workload" = url-shortener &&
  kdev -n app-dev create -k applications/url-shortener/dev/probe &&
  probe_uid=$(kdev -n app-dev get pod/probe -o jsonpath='{.metadata.uid}') &&
  config_uid=$(kdev -n app-dev get configmap/probe-client -o jsonpath='{.metadata.uid}') &&
  export probe_uid config_uid &&
  printf 'probe_uid=%s\nconfig_uid=%s\n' "${probe_uid:?}" "${config_uid:?}" &&
  kdev -n app-dev wait --for=condition=Ready pod/probe --timeout=8m
```

```bash
original=$(kdev -n app-dev exec probe -- python3 /probe/client.py seed) &&
  kdev -n app-dev exec probe -- python3 /probe/client.py check "${original:?}" a
```

Run the check again with `b` after promotion and `a` after rollback. The original link should return 307 from PostgreSQL throughout. The second origin should return 422 on A and 201 on B.

</details>

## Network policies

The [Kubernetes baseline](../kubernetes-baseline/) separates cluster setup from ongoing policy reconciliation. The installer applies [namespaces](../kubernetes-baseline/namespaces/) once per cluster. Argo CD keeps the selected workload’s [network policies](../kubernetes-baseline/network-policies/) in sync with Git.

[Default deny](../kubernetes-baseline/namespaces/base/default-deny.yaml) blocks ingress before the network child syncs. [Hello World](../kubernetes-baseline/network-policies/overlays/hello-world/) allows the `http-client` caller. [Go](../kubernetes-baseline/network-policies/overlays/url-shortener/) allows the probe to call the API and permits only the API and migration Job to reach PostgreSQL on TCP 5432. These rules leave egress unrestricted.

Inspect `kdev -n data-dev get networkpolicy api-to-database -o yaml` for Go. Compare source namespace and pod labels with the selectors. The [network project](../argocd/projects/platform-network.yaml) owns exceptions separately from [workload delivery](../argocd/projects/delivery.yaml). Both share a controller. The [dashboard role](../argocd/rbac/data-dev-network.yaml) can list namespace-wide events in `data-dev` to display policy events. It cannot read database Secrets or pod logs. Anyone able to create pods with allowed labels can match a rule. Use admission controls or additional isolation with untrusted tenants.

## Inspect scaling

Check `kdev -n app-dev get hpa` and `kdev -n app-dev top pods`. The HPA targets 70% of requested CPU. Preview sums both services at their peak, including surge, draining replicas and probes. See [quota](../kubernetes-baseline/namespaces/base/quota.yaml). The optional [Go VPA](../applications/url-shortener/dev/vpa.yaml) provides recommendations where supported. It leaves live resource requests unchanged. [Review capacity](../infra/live/dev/cluster/README.md#cluster-mode-and-scaling) before changing limits.

## Bring your own service

Start in a public fork with a Linux container that runs as a non-root user with a read-only root filesystem. Pick a lowercase DNS label beginning with a letter, up to 53 characters. The name selects the app’s dev settings and its Kustomize overlay, which adapts the shared network policy for that app. Names starting with `net-` and the controller and test client names are reserved.

```bash
mkdir -p applications/orders/dev kubernetes-baseline/network-policies/overlays/orders
cp applications/hello-world/dev/{values,image}.yaml applications/orders/dev/
sed 's/name: hello-world/name: orders/' kubernetes-baseline/network-policies/overlays/hello-world/kustomization.yaml > kubernetes-baseline/network-policies/overlays/orders/kustomization.yaml
```

1. In `applications/orders/dev/`, put the public image reference and SHA-256 digest in `image.yaml`. Set user ID, port, health paths and resources in `values.yaml`. Check the [chart schema](../helm/charts/http-application/values.schema.json). Keep secrets out of values and Git.
2. Review [allowed callers](../kubernetes-baseline/network-policies/base/client-to-http.yaml) and the new overlay. For the optional A/B exercise, put only the changes in `examples/release-a-b/orders/release-b.yaml`. Run `make preview WORKLOAD=orders` and verify the image supports Linux amd64 and anonymous pulls.
3. Commit and publish the reviewed files. After [project setup](google-cloud.md#new-project), run `make dev-up WORKLOAD=orders GITOPS_REPO=https://github.com/OWNER/REPO.git` with your fork URL. A standard HTTP service needs no Python or chart changes. To run a second service alongside it, add `EXTRA_APPS=hello-world`. Additional services must be stateless. A service with the migration Job must be primary.

The namespace is shared. Treat the apps as mutually trusted because a pod spec can mount namespace Secrets. Use separate namespaces and restricted deployment identities for unrelated tenants.

## Verification record

| Check | Evidence |
| --- | --- |
| Local | `make check` covers operator controls, rendered resources and mocked Terraform plans. `make chart-check` verifies the upstream chart and its permissions. |
| GKE | [Earlier direct-Application deployment](https://github.com/WarriorIcon/kubernetes-delivery-platform/commit/e18af70e134f28bcdf5c7ae864e6ba050ff3674c) ran release A with two ready API pods, PostgreSQL, a completed migration and a bound disk. An in-cluster request verified a stored redirect and the origin restriction. Teardown removed the disk, cluster and network. |
| Next live run | Verify the parent-driven lifecycle, both services, A → B → A with traffic and a fresh-checkout recovery. Check the optional tracking path separately. Exercise the independent [Cloud Run rollout](cloud-run.md). |
