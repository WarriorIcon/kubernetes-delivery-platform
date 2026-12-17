# Deploy, promote and roll back on GKE

Start after [preparing a release and provisioning GKE](google-cloud.md#choose-a-target). Work in Bash at the repository root on the same reviewed commit. Choose one workload per deployment. Stop on any failed check.

| Release | A → B → A | Verification |
| --- | --- | --- |
| [HTTP service](#http-service) | Helm switches between two pinned image digests. | Check the image and response version after each rollout. |
| [Go URL shortener](#go-url-shortener) | Helm overrides one destination rule and the release label. The image stays fixed. | Check the API and follow one PostgreSQL link during both rollouts. |

## Install Argo CD

Run once in a fresh cluster. [Session helpers](../scripts/cluster.sh) check the target and release. `kdev` runs kubectl with an explicit kubeconfig, context and server. Review the project, Git SHA, selected workload and `app-dev` destination. Autopilot provisions capacity as workloads arrive.

```bash
source scripts/cluster.sh && kdev get nodes && cat "$argo/network-application.yaml" "$argo/application.yaml"
```

Review the [Helm values](../deploy/argocd/values-dev.yaml), [workload permissions](../deploy/argocd/access.yaml) and [network policies](#network-policies). The [installer](../scripts/install-argo.sh) creates [operator-owned namespace controls](../deploy/platform/namespaces/) with Kustomize, verifies ingress isolation, installs Argo CD with Helm and creates two restricted projects. It waits for the selected ingress rules to sync before you start the workload. Initial scheduling can take several minutes.

```bash
make argo-install
```

<details>
<summary>Inspect the chart or recover an interrupted installation</summary>

Use `make chart-template | less` to inspect the rendered chart. If installation stops, check `helm status argocd -n argocd --kubeconfig "$KUBECONFIG" --kube-context "$ctx" --kube-apiserver "$server"`, `kdev get crd` and `kdev -n argocd get deploy,sts,svc,pods`. Compare with the install steps. The installer uses create-only operations. Review each existing namespace object against `kubectl kustomize deploy/platform/namespaces/app-dev` (also `data-dev` if selected). Resume only missing steps in the installer, including the baseline checks. If the policy Application exists, inspect it with `kdev -n argocd describe application network-policy` and run `wait_network` after reconciliation. Never adopt existing policies or bypass a failed check.

</details>

## Network policies

Kustomize builds [the default deny](../deploy/platform/namespaces/base/default-deny.yaml) and quotas for each namespace. The operator installs these before Argo CD has access. The [network Application](../deploy/argocd/network-application.yaml) renders one [workload overlay](../deploy/platform/overlays/) at the same pinned commit. The delivery project cannot change network rules.

| Overlay | Allowed traffic |
| --- | --- |
| [HTTP](../deploy/platform/overlays/http-service/) | Pods labeled `http-client` in `app-dev` can reach the HTTP service on the named TCP port `http`. |
| [Go](../deploy/platform/overlays/url-shortener/) | The probe can reach the API. Only the API in `app-dev` and the migration Job in `data-dev` can reach PostgreSQL in `data-dev` on TCP 5432. |

<details>
<summary>Inspect live rules and permissions</summary>

Use `kdev -n app-dev get networkpolicy`. The PostgreSQL option also creates `data-dev`. For Go, run `kdev -n data-dev get networkpolicy` and compare `kdev -n data-dev get networkpolicy api-to-database -o yaml` with the source file. Both the source namespace and pod labels must match. A probe pod should be unable to connect directly to PostgreSQL. These rules leave egress unrestricted.

The [delivery project](../deploy/argocd/project.yaml) cannot sync policies. The [network project](../deploy/argocd/network-project.yaml) can sync only NetworkPolicies. Both use the same controller. Its [workload namespace role](../deploy/argocd/network-access.yaml) and [database role](../deploy/argocd/network-db-access.yaml) limit updates to named exceptions and grant no policy deletion. The [controller cache](https://github.com/argoproj/argo-cd/blob/v3.6.7/gitops-engine/pkg/cache/cluster.go#L1122-L1169) needs matching list and watch permissions for workload kinds across registered namespaces. The database role grants no access to Secrets, logs or exec.

[Kubernetes cannot restrict create by name](https://kubernetes.io/docs/reference/access-authn-authz/rbac/#referring-to-resources). Restrict edits to the projects, Applications and policy sources to trusted operators. Anyone who can set a pod label in an allowed namespace could match a rule. For untrusted tenants, enforce admission controls or isolate the controllers and workloads.

</details>

## Watch in the dashboard

Use a dedicated terminal for this optional [local tunnel](https://argo-cd.readthedocs.io/en/release-3.6/getting_started/). Keep it separate from the operator and probe terminals.

```bash
source scripts/cluster.sh && kdev -n argocd port-forward --address=127.0.0.1 svc/argocd-server 8443:443
```

Open `https://127.0.0.1:8443`. Follow the linked initial admin login procedure privately using `kdev`. Rotate the password and remove the initial password Secret. Under **Applications**, check that `network-policy` is Synced and Healthy. After deploying A, select `http-service` or `url-shortener`. Watch the Helm values files, resource tree, sync status and health. A healthy Deployment alone cannot tell you which configuration is running.

**Why change the Application?** This Application has automated sync and self-healing enabled. [Argo CD 3.6](https://argo-cd.readthedocs.io/en/release-3.6/user-guide/auto_sync/) requires disabling auto-sync for a historical rollback through **History and Rollback**. The [UI offers to do that](https://github.com/argoproj/argo-cd/blob/v3.6.7/ui/src/app/applications/components/application-details/application-details.tsx#L260-L277). Here we keep auto-sync on and restore the desired source settings. A direct `kubectl rollout undo` can be reversed by the controller.

## Deploy A

Choose the section that matches the release you prepared. Stay in the operator terminal unless noted. Once A is healthy, you can [test allowed and denied connections](#verify-connectivity) before starting the rollout.

### HTTP service

<details>
<summary>Start a stateless workload without the database or GHCR</summary>

Prepare this path with `make release-ready WORKLOAD=http-service` before provisioning. Check [release A](../deploy/applications/http-service/values.yaml) and [release B](../deploy/applications/http-service/release-b.yaml). The sample uses two public Google `hello-app` images. For your own service, keep the commands below and replace the sample response check. No database setup or PVC is required on this path.

```bash
check_target && test "$storage" = stateless &&
  existing=$(kdev -n app-dev get "deployment/$workload" "service/$workload" "hpa/$workload" --ignore-not-found -o name) &&
  test -z "$existing" && kdev create -f "$argo/application.yaml" && wait_release a
```

**After each phase**, start a fresh tunnel in a second terminal. A previous tunnel may still point to an old pod.

```bash
source scripts/cluster.sh && kdev -n app-dev port-forward --address=127.0.0.1 "svc/$workload" 8085:8080
```

In the operator terminal, run `curl -fsS http://127.0.0.1:8085/`. Expect version 1.0.0, then 2.0.0, then 1.0.0 for the supplied images. Compare the live pod image with the selected digest. Stop the tunnel with Ctrl+C before each change. This checks one selected pod. The [network policy](../deploy/platform/overlays/http-service/kustomization.yaml) allows in-cluster traffic to the named HTTP port from `app-dev` pods labeled `app.kubernetes.io/name=http-client`.

</details>

### Go URL shortener

<details>
<summary>Initialize PostgreSQL and check the original link</summary>

Prepare this path with `make release-ready WORKLOAD=url-shortener` before provisioning. [Bootstrap PostgreSQL](../scripts/database.py) with TLS, a StatefulSet and a migration Job. Confirm that the claim is Bound and the Job completed.

```bash
check_target && test "$workload" = url-shortener && python3 scripts/database.py bootstrap &&
  kdev -n data-dev get sts,pvc,job &&
  kdev -n app-dev create -k deploy/applications/url-shortener/probe &&
  probe_uid=$(kdev -n app-dev get pod/probe -o jsonpath='{.metadata.uid}') &&
  config_uid=$(kdev -n app-dev get configmap/probe-client -o jsonpath='{.metadata.uid}') &&
  kdev -n app-dev wait --for=condition=Ready pod/probe --timeout=8m
```

Recheck the migration against the current volume and image. Create the Application only when its resource names are free.

```bash
check_target && python3 scripts/database.py verify &&
  existing=$(kdev -n app-dev get deployment/url-shortener service/url-shortener hpa/url-shortener --ignore-not-found -o name) &&
  test -z "$existing" && kdev create -f "$argo/application.yaml" && wait_release a
```

Seed one link. Keep this terminal open. `check_link` verifies the volume identity, redirect and rule.

```bash
check_link() {
  local uid
  [[ $workload == url-shortener && ( $1 == a || $1 == b ) ]] &&
    uid=$(kdev -n data-dev get pvc data-postgres-0 -o jsonpath='{.metadata.uid}') &&
    [[ "$uid" == "${claim:?}" ]] &&
    kdev -n app-dev exec probe -- python3 /probe/client.py check "${original:?}" "$1"
}
claim=$(kdev -n data-dev get pvc data-postgres-0 -o jsonpath='{.metadata.uid}') &&
  original=$(kdev -n app-dev exec probe -- python3 /probe/client.py seed) &&
  echo "$original" && check_link a
```

In a separate probe terminal, paste the original `/r/…` path. Wait for the first progress report before promotion.

```bash
source scripts/cluster.sh && read -r -p 'Original path: ' original &&
  kdev -n app-dev exec probe -- python3 -u /probe/client.py watch "${original:?}" --seconds 900
```

</details>

## Verify connectivity

<details>
<summary>Optional · Test ingress from inside the cluster after A is healthy</summary>

Port forwarding alone cannot establish which pods can connect. In the operator terminal, use a fresh TCP connection for each check. DNS errors, connection refusals and failed exec calls are inconclusive. A timeout is consistent with filtering. Confirm the destination still has ready endpoints.

**HTTP sample** — This [temporary client](../deploy/checks/http-client.yaml) runs for at most five minutes. Expect a connection with the allowed label. Remove only that label from the temporary pod, allow time for policy propagation and repeat. Expect a timeout. No policy changes are required.

```bash
check_target && test "$workload" = http-service &&
  client=$(kdev create -f deploy/checks/http-client.yaml -o name) &&
  uid=$(kdev -n app-dev get "${client:?}" -o jsonpath='{.metadata.uid}') &&
  kdev -n app-dev wait --for=condition=Ready "$client" --timeout=4m
```

```bash
same_client() {
  [[ ${client:?} == pod/http-check-* ]] &&
    [[ $(kdev -n app-dev get "$client" -o jsonpath='{.metadata.uid}') == "${uid:?}" ]]
}
connect_http() {
  same_client && kdev -n app-dev exec "$client" -- python3 -c \
    'import socket; socket.create_connection(("http-service", 8080), 4).close(); print("TCP connected")'
}
connect_http && same_client && kdev -n app-dev label "$client" app.kubernetes.io/name-
```

Run `connect_http` again after label removal. Inspect both results and remove the client, even if the test failed.

```bash
check_target && same_client && kdev -n app-dev delete "$client"
```

**Go** — A working original link and a healthy API establish the normal route. The probe is allowed to reach the API but should time out against PostgreSQL directly.

```bash
check_target && test "$workload" = url-shortener &&
  kdev -n app-dev exec probe -- python3 -c \
    'import socket; socket.create_connection(("postgres.data-dev.svc.cluster.local", 5432), 4).close(); raise SystemExit("Unexpected PostgreSQL access")'
```

</details>

## Promote and roll back

The [release helper](../scripts/release.py) prepares two JSON patches. Each checks ownership, project, destination and current source. Both apps start with `values.yaml`. Promotion adds the optional `release-b.yaml` override. Rollback removes it. Skip this section for a single release. Both choices live at the same pinned commit. The operator updates the live Application, Argo CD reconciles it, and Kubernetes rolls the pods.

| Expected observation | A | B | Restored A |
| --- | --- | --- | --- |
| Helm files | Base | Base + B | Base |
| Create a link to `example.org` | 422 | 201 | 422 |
| Follow the original link | 307 | 307 | 307 |

Inspect `$argo/promote.yaml`. Promote B from the operator terminal.

```bash
check_target && kdev -n argocd patch "$app" --type=json --patch-file "$argo/promote.yaml" &&
  wait_release b
```

Check the HTTP version through a fresh tunnel or run `check_link b` for the shortener. Verify the image, HPA and ready replicas. If B fails, inspect `kdev -n argocd describe "$app"` and events. Wait for any active sync to finish. Never bypass a rejected patch.

Inspect `$argo/rollback.yaml`. Restore A even if the B probe failed.

```bash
check_target && kdev -n argocd patch "$app" --type=json --patch-file "$argo/rollback.yaml" &&
  wait_release a
```

Repeat the HTTP check or run `check_link a`. Confirm the original behavior, **Synced**, **Healthy** and two or more available replicas. The probe must keep checking the same link.

## Inspect scaling

```bash
kdev -n app-dev get hpa "$workload" &&
  kdev -n app-dev get deployment "$workload" &&
  kdev -n app-dev top pods
```

The HPA targets 70% of requested CPU with 2–3 replicas. Wait for metrics on new pods. A quiet service can stay at two replicas. The rollout surge is separate from scaling. [Review capacity](../infra/live/dev/cluster/README.md#cluster-mode-and-scaling) before load tests.

<details>
<summary>Optional · Inspect VPA recommendations for the Go API</summary>

Only use this when a VPA recommender is available. [The policy](../deploy/applications/url-shortener/vpa.yaml) uses `Off`, so recommendations leave live resource requests unchanged.

```bash
check_target && test "$workload" = url-shortener &&
  kdev get crd verticalpodautoscalers.autoscaling.k8s.io &&
  vpa_uid=$(kdev create -f deploy/applications/url-shortener/vpa.yaml -o jsonpath='{.metadata.uid}') &&
  echo "${vpa_uid:?}"
```

Inspect `kdev -n app-dev describe vpa url-shortener` after representative traffic. Recommendations may take time. Keep the printed UID. With exclusive access, remove the VPA from the same shell before retirement. Stop if the UID is missing or changed.

```bash
check_target && test "$workload" = url-shortener &&
  current=$(kdev -n app-dev get vpa url-shortener -o jsonpath='{.metadata.uid}') &&
  test "${current:?}" = "${vpa_uid:?}" &&
  kdev delete -f deploy/applications/url-shortener/vpa.yaml
```

</details>

## Retire the workload

For the shortener, capture the [probe](../deploy/applications/url-shortener/probe/client.py) report marked `"final": true` after 900 seconds. Record the interval, requests, failures and p95. Mark interrupted runs or missed rollouts as incomplete. Preserve the cleanup deadline.

**Go only** · Remove the optional test client from the same shell after recording results. Check the UIDs before deleting either object. If this session was lost, inspect ownership and the original creation records first.

```bash
check_target && test "$workload" = url-shortener &&
  test "$(kdev -n app-dev get pod/probe -o jsonpath='{.metadata.uid}')" = "${probe_uid:?}" &&
  test "$(kdev -n app-dev get configmap/probe-client -o jsonpath='{.metadata.uid}')" = "${config_uid:?}" &&
  kdev -n app-dev delete pod/probe configmap/probe-client
```

Stop tunnels with Ctrl+C. Inspect `kdev -n argocd get applications.argoproj.io`, `kdev -n app-dev get all` and `kdev get pv`. For Go, also inspect `kdev -n data-dev get all,pvc`. Verify the selected workload and project. **Retiring a PostgreSQL-backed service permanently deletes its database and disk.** Retirement detaches both Applications, removes the selected workload and its tracked allow rules, and keeps default-deny ingress until namespace deletion. The HTTP path does not touch database storage.

```bash
python3 scripts/retire.py
```

Verify storage is gone, then [retire the platform and cluster](google-cloud.md#retire-dev-compute). Keep private credentials for retries until cleanup is verified.

**Before reusing PostgreSQL**, confirm the old database, Secrets, PVC and backing disk are gone and no restore depends on them. Only then move the entire `$dev/database/$project/identity` directory into protected storage outside Git. Bootstrap reuses existing credentials, including 90-day certificates. With no remaining database or local identity it creates a fresh set. Never rotate by moving files on an active deployment.

## Verification record

Local checks cover rendered permissions, both applications on the shared chart and guarded A → B → A changes. The [public shortener image check](https://github.com/WarriorIcon/go-url-shortener/actions/runs/49844142004) passed. Live admission, cluster permissions, traffic, scaling and teardown still require operator verification.

## Release inputs

### Bring your own service

In a public fork, give your service a lowercase DNS label starting with a letter (up to 53 characters). Use the same name for the values directory and policy overlay. This example adds `orders`.

```bash
mkdir -p deploy/applications/orders deploy/platform/overlays/orders
cp deploy/applications/http-service/values.yaml deploy/applications/orders/
sed 's/name: http-service/name: orders/' deploy/platform/overlays/http-service/kustomization.yaml > deploy/platform/overlays/orders/kustomization.yaml
```

1. Edit `deploy/applications/orders/values.yaml`. Pin a publicly pullable Linux image by SHA-256, set the non-root user, listening port and health paths. The internal Service stays on port 8080. Confirm the process works with a read-only filesystem.
2. Check the [chart defaults](../deploy/charts/http-service/values.yaml) and [schema](../deploy/charts/http-service/values.schema.json). Set CPU in millicores and memory in Mi. Quote public `env` strings. Optional `secretFiles` lists a pre-existing `application-` Secret and its keys for read-only mounting at `/run/secrets`. Provision it privately. Never put credentials in Git or Helm values.
3. Inspect the [ingress base](../deploy/platform/base/client-to-http.yaml) and your overlay. It selects `orders` and permits the `http-client` label. Review caller identity, RBAC, protocol and the corresponding policy test before broadening access.
4. Optionally add `deploy/applications/orders/release-b.yaml` with only the changed values. Run `make preview WORKLOAD=orders` and `make check`. Publish the reviewed changes, then prepare from that commit.

```bash
make release-ready WORKLOAD=orders GITOPS_REPO=https://github.com/OWNER/REPO.git
```

Check anonymous pulls for each image. The helper verifies GHCR manifest digests and inspects platform entries in indexes. Other registries and single-image platform compatibility need independent verification. Review both generated Application sources under `$argo` before installation. [Private release files](google-cloud.md#local-profile) are specific to this checkout.

After [provisioning](google-cloud.md#choose-a-target) and installing Argo CD, run the [HTTP steps](#http-service) with a response check appropriate to your API. Each installation manages one service.

<details>
<summary>Use the optional PostgreSQL instance with your own service</summary>

Before publishing, add a reviewed `migrate.yaml` beside your values and `postgres.yaml` in the corresponding Kustomize overlay. Include the latter in its resources. Adapt the [example Job](../deploy/applications/url-shortener/migrate.yaml) and [ingress selectors](../deploy/platform/overlays/url-shortener/postgres.yaml) to your image and workload. Review the migration command carefully. It runs from the approved base image with administrator credentials.

This option requires an application that supports PostgreSQL over TLS. Use `postgres.data-dev.svc.cluster.local`, matching database and user identifiers, and mount only `app_password` and `ca.crt` from `application-db`. Use the `http-client` caller for a normal HTTP service. The optional example probe belongs only to the Go application. Verify the two-namespace plan before the first platform apply.

After installing Argo CD, check the workload name and both policy sets. Then initialize the database and verify the migration and its storage before creating the Application.

```bash
source scripts/cluster.sh && test "$storage" = postgres &&
  wait_network && python3 scripts/database.py bootstrap &&
  kdev -n data-dev get statefulset,pvc,job &&
  python3 scripts/database.py verify &&
  existing=$(kdev -n app-dev get "deployment/$workload" "service/$workload" "hpa/$workload" --ignore-not-found -o name) &&
  test -z "$existing" && kdev create -f "$argo/application.yaml" && wait_release a
```

Verify a write and a read through the application, then repeat the read after each rollout. Retiring any PostgreSQL installation deletes its data. Preserve anything needed for recovery first.

</details>

## Deploy another version

Keep the cluster, namespace controls and database running. Prepare a values-only commit in the same repository. For an HTTP service, update the base values or the candidate. For PostgreSQL, change **only the candidate** and keep it compatible with the existing schema and migration. A schema upgrade requires its own migration and recovery plan.

Start from a healthy A with exclusive access. If B is running, this workflow requires restoring A first. Stop on any unexpected diff, failed check or active sync. Review the full target SHA in GitHub, fetch it and inspect the change.

```bash
check_target && wait_network && wait_release a &&
  previous=$(git rev-parse HEAD) &&
  git fetch origin main &&
  next=$(git rev-parse origin/main) &&
  python3 scripts/release.py --check-update "$next" &&
  git --no-pager diff --stat "$previous" "$next" &&
  git --no-pager diff "$previous" "$next" -- "deploy/applications/$workload/"
```

Only continue on a clean checkout after approving the exact commit. Use a feature branch in a separate checkout for preparing that change. Keep the original private lock and manifests for recovery. Use your fork URL for `GITOPS_REPO`. Leave credentials and database identity in place.

```bash
archive="$dev/release-$previous"
test -z "$(git status --porcelain)" &&
  test "$(git rev-parse HEAD)" = "${previous:?}" &&
  python3 scripts/release.py --check-update "${next:?}" &&
  git merge-base --is-ancestor "$previous" "$next" &&
  mkdir -m 700 "$archive" &&
  git merge --ff-only "$next" &&
  mv "$dev/release.json" "$argo" "$archive/" &&
  make release-ready WORKLOAD="$workload" GITOPS_REPO=https://github.com/OWNER/REPO.git &&
  source scripts/cluster.sh
```

Generate and inspect two guarded patches. They test the previous SHA, owner, project, destination and source, then update the observed commit. The helper rejects other file changes. This step makes no cluster changes.

```bash
net_patch=$(python3 scripts/release.py --repin "$previous" network) &&
  app_patch=$(python3 scripts/release.py --repin "$previous" workload) &&
  printf '%s\n' "$net_patch" "$app_patch"
```

After review, update the unchanged network overlay first, then the application. Verify A and use the [normal promotion](#promote-and-roll-back) if you added a candidate.

```bash
check_target &&
  kdev -n argocd patch applications.argoproj.io/network-policy --type=json -p "${net_patch:?}" &&
  wait_network &&
  kdev -n argocd patch "$app" --type=json -p "${app_patch:?}" &&
  wait_release a
```

The two patches are separate API calls. If interrupted, check each live source and resume only the missing step. To reverse a base change, publish a reviewed revert of the values change and repeat with the new SHA. If the new A cannot become healthy, restore the archived checkout and release files as described below and repin the changed Applications from the failed SHA back to the original commit. Never delete database storage to roll back an application.

<details>
<summary>Recover the operator checkout</summary>

Record both SHAs. Keep any newly generated release files in a separate private directory. In a clean checkout, switch back to the original reviewed commit, restore its `release.json` and `argo-install/` from the archive and source `scripts/cluster.sh`. Verify the project and both live Application sources. If either already points to the new commit, generate its reverse patch with `--repin "$next"` and the corresponding target. Inspect before applying and verify both Applications are healthy on the original commit. Do not archive or replace an active lock outside this controlled transition.

</details>
