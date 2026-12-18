# Deploy and roll back on GKE

## Read a Hello World release

Start with the [image, port and health paths](../deploy/applications/hello-world/dev/values.yaml). The [service Application template](../deploy/helm/charts/app-of-apps/templates/service-application.yaml) connects those settings to a shared chart. This excerpt shows the result for release A after Helm processes the template.

```yaml
kind: Application
metadata:
  name: hello-world
  namespace: argocd
spec:
  project: delivery
  source:
    path: deploy/helm/charts/http-application
    helm:
      valueFiles:
        - ../../../applications/hello-world/dev/values.yaml
  destination:
    namespace: app-dev
```

- **Who manages it?** The Application lives in `argocd`. Its [delivery project](../deploy/argocd/projects/delivery.yaml) limits which resources it can deploy in `app-dev`.
- **What runs?** The [HTTP chart](../deploy/helm/charts/http-application/) reads the values file relative to the chart. Argo CD renders the templates and syncs the resulting Kubernetes objects.
- **What changes for B?** Helm reads [release-b.yaml](../deploy/applications/hello-world/dev/release-b.yaml) last. Its digest overrides the base image. Returning to A removes that override.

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

[Provision the environment](google-cloud.md#choose-a-target) with `make dev-up` or `make dev-up WORKLOAD=url-shortener`. Both commands install Argo CD, register one parent and deploy release A. Add `EXTRA_APPS=hello-world` to the Go command for a second service. Only the primary changes during promotion. Keep that checkout and Git commit through teardown.

| Action | Command | What to look for |
| --- | --- | --- |
| Check the running release | `make dev-status` | One root and two children per service, ready Deployments and active autoscalers |
| Preview B locally | `make compare` or `make compare WORKLOAD=url-shortener` | Hello World changes the image. Go changes the allowed origins. |
| Promote A to B | `make promote` | A new ReplicaSet takes traffic as its pods become ready. |
| Restore A | `make rollback` | The previous image or configuration returns. |
| [Remove dev compute](google-cloud.md#retire-dev-compute) | `make dev-down` | Permanent removal of the workload, any example data, cluster and network |

### Install Argo CD

1. [Release preparation](../scripts/release.py) fills the [parent Application](../deploy/argocd/bootstrap/root-application.yaml.in) with the repository URL and checked-out Git commit. The installer reads the generated `root.yaml`. No hand edits are needed. Choose a published commit you trust.
2. The [installer](../scripts/install-argo.sh) applies the [namespace baseline](../deploy/kubernetes-baseline/namespaces/) and installs Argo CD using [these Helm settings](../deploy/argocd/bootstrap/argo-cd-values.yaml). [AppProjects](../deploy/argocd/projects/) restrict Argo CD. [Kubernetes roles](../deploy/argocd/rbac/) restrict API access.
3. The parent `kdp-root` renders the [App of Apps chart](../deploy/helm/charts/app-of-apps/). Initially it registers only [network Applications](../deploy/helm/charts/app-of-apps/templates/network-application.yaml). The primary gets `network-policy` and each additional service gets `net-<name>`.

### Deploy A

Once ingress rules and any database are ready, `make dev-up` calls [`make deploy`](../Makefile) to select phase `a` on the parent. Each [service Application](../deploy/helm/charts/app-of-apps/templates/service-application.yaml) now appears in Argo CD. The deployment checks sync, health, active autoscaling and at least two available replicas.

<details>
<summary>Resume a recovered cluster</summary>

After recovering a bare cluster, run `make release-ready` with the same options before `make argo-install`. For a stateless service follow with `make deploy`. For the Go example, first review the database manifests below and run `source scripts/cluster.sh && python3 scripts/database.py bootstrap` only on an empty installation. An existing Argo CD installation needs inspection before resuming.

</details>

### Promote and roll back

The [rolling update](../deploy/helm/charts/http-application/templates/deployment.yaml) allows one surge pod and zero unavailable replicas. Kubernetes waits for readiness before retiring old pods. This reduces disruption risk. Use a real client to measure availability. See [canary and blue-green](../examples/rollouts/) for local previews. A live switch requires the separate Argo Rollouts controller and a Rollout resource.

Release A uses `values.yaml`. B adds `release-b.yaml` at the same Git commit. [Release preparation](../scripts/release.py) builds a guarded patch for each transition. Promotion and rollback change the **parent's selected values**. The children remain under Argo CD control with auto-sync and self-healing enabled. A manual `kubectl rollout undo` can be reversed by reconciliation.

With [image tracking](promotion.md), the parent instead creates a Git file ApplicationSet for the primary. Its only dynamic input is a SHA-256 image in the approved repository. Restore the previous digest by reverting the **platform promotion PR**. The A/B commands are disabled in this mode. Keep the local checkout on the original commit through teardown. Restrict write access to the parent, its source and the Argo CD namespace to trusted administrators.

If B fails, inspect the workload and events. Wait for active sync to finish. When B is selected, `make rollback` can restore A even if B never became healthy. Stop on a rejected patch and compare the actual parent with the prepared release.

## Watch in the dashboard

Open this optional tunnel in a dedicated terminal. It serves only your local machine.

```bash
source scripts/cluster.sh && kdev -n argocd port-forward --address=127.0.0.1 svc/argocd-server 8443:443
```

Visit `https://127.0.0.1:8443`. Follow the [initial login procedure](https://argo-cd.readthedocs.io/en/release-3.6/getting_started/) privately. Rotate the admin password, verify a fresh sign-in and remove the initial admin Secret.

Open **Applications → kdp-root**. Select the workload child. Its Service (`svc`), Deployment (`deploy`) and autoscaler (`hpa`) share the workload name. Watch the release's values files and pod readiness during promotion. Expect **Synced** and **Healthy** after convergence. Check the actual application response too. When finished, stop the tunnel with Ctrl+C.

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

For Hello World, forward `svc/hello-world` in `app-dev` to `127.0.0.1` on port 8085 using the same pattern as above with `8085:8080`. Run `curl -fsS http://127.0.0.1:8085/` from a second terminal. Reconnect after each rollout. Expect versions 1.0.0, 2.0.0 and 1.0.0.

</details>

## Go URL shortener

The [PostgreSQL Service and StatefulSet](../deploy/database/postgres.yaml) run in `data-dev`. The StatefulSet attaches a 10 GiB persistent disk to a single database pod. The [migration Job](../deploy/applications/url-shortener/dev/migrate.yaml) creates the tables and permissions an empty database needs. The API uses a separate runtime identity and connects over TLS. [Database setup](../scripts/database.py) runs once outside the application release so restoring A leaves the data intact. This disposable database has no failover or backup service.

<details>
<summary>Optional · Verify a stored link across both releases</summary>

Use one terminal through teardown. Keep the client IDs privately if you close the shell. Teardown requires both IDs to remove the temporary client.

```bash
source scripts/cluster.sh && test "$workload" = url-shortener &&
  kdev -n app-dev create -k deploy/applications/url-shortener/dev/probe &&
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

Two Kustomize directories define the [Kubernetes baseline](../deploy/kubernetes-baseline/). The installer applies [namespaces](../deploy/kubernetes-baseline/namespaces/) once per cluster. Argo CD keeps the selected workload’s [network policies](../deploy/kubernetes-baseline/network-policies/) in sync with Git.

[Default deny](../deploy/kubernetes-baseline/namespaces/base/default-deny.yaml) blocks ingress before the network child syncs. [Hello World](../deploy/kubernetes-baseline/network-policies/overlays/hello-world/) allows the `http-client` caller. [Go](../deploy/kubernetes-baseline/network-policies/overlays/url-shortener/) allows the probe to call the API and permits only the API and migration Job to reach PostgreSQL on TCP 5432. These rules leave egress unrestricted.

Inspect `kdev -n data-dev get networkpolicy api-to-database -o yaml` for Go. Compare source namespace and pod labels with the selectors. The [network project](../deploy/argocd/projects/platform-network.yaml) owns exceptions separately from [workload delivery](../deploy/argocd/projects/delivery.yaml). Both share a controller. The [dashboard role](../deploy/argocd/rbac/data-dev-network.yaml) can list namespace-wide events in `data-dev` to display policy events. It cannot read database Secrets or pod logs. Anyone able to create pods with allowed labels can match a rule. Use admission controls or additional isolation with untrusted tenants.

## Inspect scaling

Check `kdev -n app-dev get hpa` and `kdev -n app-dev top pods`. The HPA targets 70% of requested CPU. Preview sums both services at their peak, including surge, draining replicas and probes. See [quota](../deploy/kubernetes-baseline/namespaces/base/quota.yaml). The optional [Go VPA](../deploy/applications/url-shortener/dev/vpa.yaml) provides recommendations where supported. It leaves live resource requests unchanged. [Review capacity](../infra/live/dev/cluster/README.md#cluster-mode-and-scaling) before changing limits.

## Bring your own service

Start in a public fork with a Linux container that runs as a non-root user with a read-only root filesystem. Pick a lowercase DNS label beginning with a letter, up to 53 characters. The name selects the app’s dev settings and its Kustomize overlay, which adapts the shared network policy for that app. Names starting with `net-` and the controller and test client names are reserved.

```bash
mkdir -p deploy/applications/orders/dev deploy/kubernetes-baseline/network-policies/overlays/orders
cp deploy/applications/hello-world/dev/values.yaml deploy/applications/orders/dev/
sed 's/name: hello-world/name: orders/' deploy/kubernetes-baseline/network-policies/overlays/hello-world/kustomization.yaml > deploy/kubernetes-baseline/network-policies/overlays/orders/kustomization.yaml
```

1. Edit `deploy/applications/orders/dev/values.yaml`. Pin the public image by SHA-256. Set user ID, port, health paths and resources. Check the [chart schema](../deploy/helm/charts/http-application/values.schema.json). Keep secrets out of values and Git.
2. Review [allowed callers](../deploy/kubernetes-baseline/network-policies/base/client-to-http.yaml) and the new overlay. Optionally add `release-b.yaml` with only the changed values. Run `make preview WORKLOAD=orders` and verify the image supports Linux amd64 and anonymous pulls.
3. Commit and publish the reviewed files. After [project setup](google-cloud.md#new-project), run `make dev-up WORKLOAD=orders GITOPS_REPO=https://github.com/OWNER/REPO.git` with your fork URL. A standard HTTP service needs no Python or chart changes. To run a second service alongside it, add `EXTRA_APPS=hello-world`. Additional services must be stateless. A service with the migration Job must be primary.

The namespace is shared. Treat the apps as mutually trusted because a pod spec can mount namespace Secrets. Use separate namespaces and restricted deployment identities for unrelated tenants.

## Verification record

| Check | Evidence |
| --- | --- |
| Local | `make check` covers operator controls, rendered resources and mocked Terraform plans. `make chart-check` verifies the upstream chart and its permissions. |
| GKE | [Earlier direct-Application deployment](https://github.com/WarriorIcon/kubernetes-delivery-platform/commit/e18af70e134f28bcdf5c7ae864e6ba050ff3674c) ran release A with two ready API pods, PostgreSQL, a completed migration and a bound disk. An in-cluster request verified a stored redirect and the origin restriction. Teardown removed the disk, cluster and network. |
| Next live run | Verify the parent-driven lifecycle, both services, A → B → A with traffic and a fresh-checkout recovery. Check the optional tracking path separately. Exercise the independent [Cloud Run rollout](cloud-run.md). |
