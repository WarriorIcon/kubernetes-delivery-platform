# Deploy, promote and roll back on GKE

Start after [preparing a release and provisioning GKE](google-cloud.md#choose-a-target). Work in Bash at the repository root on the same reviewed commit. Choose one workload per deployment. Stop on any failed check.

| Release | A → B → A | Verification |
| --- | --- | --- |
| [HTTP service](#http-service) | Helm switches between two pinned image digests. | Check the image and response version after each rollout. |
| [Go URL shortener](#go-url-shortener) | Kustomize changes a destination rule. The image stays fixed. | Check the API and follow one PostgreSQL link during both rollouts. |

## Install Argo CD

Run once in a fresh cluster. [Session helpers](../scripts/cluster.sh) check the target and release. `kdev` runs kubectl with an explicit kubeconfig, context and server. Review the project, Git SHA, selected workload and `lab-dev` destination. Autopilot provisions capacity as workloads arrive.

```bash
source scripts/cluster.sh && kdev get nodes && cat "$argo/network-application.yaml" "$argo/application.yaml"
```

Review the [Helm values](../deploy/argocd/values-dev.yaml), [workload permissions](../deploy/argocd/access.yaml) and [network policies](#network-policies). The [installer](../scripts/install-argo.sh) checks the namespace defaults, installs Argo CD with Helm and creates two restricted projects. It waits for the selected ingress rules to sync before you start the workload. Initial scheduling can take several minutes.

```bash
make argo-install
```

<details>
<summary>Inspect the chart or recover an interrupted installation</summary>

Use `make chart-template | less` to inspect the rendered chart. If installation stops, check `helm status argocd -n argocd --kubeconfig "$KUBECONFIG" --kube-context "$ctx" --kube-apiserver "$server"`, `kdev get crd` and `kdev -n argocd get deploy,sts,svc,pods`. Compare with the install steps. Resume only missing steps. If the policy Application exists, inspect it with `kdev -n argocd describe application network-policy` and run `wait_network` after reconciliation. Never adopt existing policies or bypass a failed check.

</details>

## Network policies

Terraform sets [default-deny ingress](../infra/modules/kube-baseline/network_policy.tf) in each provisioned namespace. The [network-policy Application](../deploy/argocd/network-application.yaml) selects **one file** from the same pinned commit as the workload. Promotion and rollback leave it unchanged.

| File | Permitted pod traffic |
| --- | --- |
| [http-service.yaml](../deploy/platform/network-policies/http-service.yaml) | `http-client` → `http-service` on the named TCP port `http` in `lab-dev` |
| [url-shortener.yaml](../deploy/platform/network-policies/url-shortener.yaml) | `probe` → `url-shortener` on TCP 8080. The API in `lab-dev` and migration Job in `lab-dev-db` can reach PostgreSQL in `lab-dev-db` on TCP 5432. |

<details>
<summary>Inspect live rules and permissions</summary>

Use `kdev -n lab-dev get networkpolicy`. Only the Go example creates `lab-dev-db`. For Go, run `kdev -n lab-dev-db get networkpolicy` and compare `kdev -n lab-dev-db get networkpolicy api-to-database -o yaml` with the source file. Both the source namespace and pod labels must match. A probe pod should be unable to connect directly to PostgreSQL. These rules leave egress unrestricted.

The [delivery project](../deploy/argocd/project.yaml) cannot sync policies. The [network project](../deploy/argocd/network-project.yaml) can sync only NetworkPolicies. Both use the same controller. Its [workload namespace role](../deploy/argocd/network-access.yaml) and [Go-only database role](../deploy/argocd/network-db-access.yaml) limit updates to named exceptions and grant no policy deletion. The [controller cache](https://github.com/argoproj/argo-cd/blob/v3.6.7/gitops-engine/pkg/cache/cluster.go#L1122-L1169) needs matching list and watch permissions for workload kinds across registered namespaces. The database role grants no access to Secrets, logs or exec.

[Kubernetes cannot restrict create by name](https://kubernetes.io/docs/reference/access-authn-authz/rbac/#referring-to-resources). Restrict edits to the projects, Applications and policy sources to trusted operators. Anyone who can set a pod label in an allowed namespace could match a rule. For untrusted tenants, enforce admission controls or isolate the controllers and workloads.

</details>

## Watch in the dashboard

Use a dedicated terminal for this optional [local tunnel](https://argo-cd.readthedocs.io/en/release-3.6/getting_started/). Keep it separate from the operator and probe terminals.

```bash
source scripts/cluster.sh && kdev -n argocd port-forward --address=127.0.0.1 svc/argocd-server 8443:443
```

Open `https://127.0.0.1:8443`. Follow the linked initial admin login procedure privately using `kdev`. Rotate the password and remove the initial password Secret. Under **Applications**, check that `network-policy` is Synced and Healthy. After deploying A, select `http-service` or `url-shortener`. Watch the source path or Helm values file, resource tree, sync status and health. A healthy Deployment alone cannot tell you which configuration is running.

**Why change the Application?** This Application has automated sync and self-healing enabled. [Argo CD 3.6](https://argo-cd.readthedocs.io/en/release-3.6/user-guide/auto_sync/) requires disabling auto-sync for a historical rollback through **History and Rollback**. The [UI offers to do that](https://github.com/argoproj/argo-cd/blob/v3.6.7/ui/src/app/applications/components/application-details/application-details.tsx#L260-L277). Here we keep auto-sync on and restore the desired source settings. A direct `kubectl rollout undo` can be reversed by the controller.

## Deploy A

Choose the section that matches the release you prepared. Stay in the operator terminal unless noted. Once A is healthy, you can [test allowed and denied connections](#verification-record) before starting the rollout.

### HTTP service

<details>
<summary>Start a stateless workload without the database or GHCR</summary>

Prepare this path with `make release-ready WORKLOAD=http-service` before provisioning. Check [release A](../deploy/http-service/values.yaml) and [release B](../deploy/http-service/release-b.yaml). The sample uses two public Google `hello-app` images. No database setup, PVC or shortener repository is required.

```bash
check_target && test "$workload" = http-service &&
  existing=$(kdev -n lab-dev get deployment/http-service service/http-service hpa/http-service --ignore-not-found -o name) &&
  test -z "$existing" && kdev create -f "$argo/application.yaml" && wait_release a
```

**After each phase**, start a fresh tunnel in a second terminal. A previous tunnel may still point to an old pod.

```bash
source scripts/cluster.sh && kdev -n lab-dev port-forward --address=127.0.0.1 svc/http-service 8085:8080
```

In the operator terminal, run `curl -fsS http://127.0.0.1:8085/`. Expect version 1.0.0, then 2.0.0, then 1.0.0 for the supplied images. Compare the live pod image with the selected digest. Stop the tunnel with Ctrl+C before each change. This checks one selected pod. The [network policy](../deploy/platform/network-policies/http-service.yaml) allows in-cluster traffic to the named HTTP port from `lab-dev` pods labeled `app.kubernetes.io/name=http-client`.

</details>

### Go URL shortener

<details>
<summary>Initialize PostgreSQL and check the original link</summary>

Prepare this path with `make release-ready` before provisioning. [Bootstrap PostgreSQL](../scripts/database.py) with TLS, a StatefulSet and a migration Job. Confirm that the claim is Bound and the Job completed.

```bash
test "$workload" = url-shortener && python3 scripts/database.py bootstrap &&
  kdev -n lab-dev-db get sts,pvc,job &&
  kdev -n lab-dev create -k deploy/probe &&
  kdev -n lab-dev wait --for=condition=Ready pod/probe --timeout=8m
```

Recheck the migration against the current volume and image. Create the Application only when its resource names are free.

```bash
check_target && python3 scripts/database.py verify &&
  existing=$(kdev -n lab-dev get deployment/url-shortener service/url-shortener hpa/url-shortener --ignore-not-found -o name) &&
  test -z "$existing" && kdev create -f "$argo/application.yaml" && wait_release a
```

Seed one link. Keep this terminal open. `check_link` verifies the volume identity, redirect and rule.

```bash
claim=$(kdev -n lab-dev-db get pvc data-postgres-0 -o jsonpath='{.metadata.uid}') &&
  original=$(kdev -n lab-dev exec probe -- python3 /probe/client.py seed) &&
  echo "$original" && check_link a
```

In a separate probe terminal, paste the original `/r/…` path. Wait for the first progress report before promotion.

```bash
source scripts/cluster.sh && read -r -p 'Original path: ' original &&
  kdev -n lab-dev exec probe -- python3 -u /probe/client.py watch "${original:?}" --seconds 900
```

</details>

## Promote and roll back

The [release helper](../scripts/release.py) prepares two JSON patches. Each checks ownership, project, destination and current source. Only the Helm values file or Kustomize path changes. Both choices live at the same pinned commit. The operator updates the live Application, Argo CD reconciles it, and Kubernetes rolls the pods.

| Expected observation | A | B | Restored A |
| --- | --- | --- | --- |
| HTTP values file | `values.yaml` | `release-b.yaml` | `values.yaml` |
| Go overlay | `deploy/shortener/a` | `deploy/shortener/b` | `deploy/shortener/a` |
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
kdev -n lab-dev get hpa "$workload" &&
  kdev -n lab-dev get deployment "$workload" &&
  kdev -n lab-dev top pods
```

The HPA targets 70% of requested CPU with 2–3 replicas. Wait for metrics on new pods. A quiet service can stay at two replicas. The rollout surge is separate from scaling. [Review capacity](../infra/live/dev/cluster/README.md#cluster-mode-and-scaling) before load tests.

<details>
<summary>Optional · Inspect VPA recommendations for the Go API</summary>

Only use this when a VPA recommender is available. [The policy](../deploy/recommendations/shortener-vpa.yaml) uses `Off`, so recommendations leave live resource requests unchanged.

```bash
check_target && test "$workload" = url-shortener &&
  kdev get crd verticalpodautoscalers.autoscaling.k8s.io &&
  vpa_uid=$(kdev create -f deploy/recommendations/shortener-vpa.yaml -o jsonpath='{.metadata.uid}') &&
  echo "${vpa_uid:?}"
```

Inspect `kdev -n lab-dev describe vpa url-shortener` after representative traffic. Recommendations may take time. Keep the printed UID. With exclusive access, remove the VPA from the same shell before retirement. Stop if the UID is missing or changed.

```bash
check_target && test "$workload" = url-shortener &&
  current=$(kdev -n lab-dev get vpa url-shortener -o jsonpath='{.metadata.uid}') &&
  test "${current:?}" = "${vpa_uid:?}" &&
  kdev delete -f deploy/recommendations/shortener-vpa.yaml
```

</details>

## Retire the workload

For the shortener, capture the [probe](../deploy/probe/client.py) report marked `"final": true` after 900 seconds. Record the interval, requests, failures and p95. Mark interrupted runs or missed rollouts as incomplete. Preserve the cleanup deadline.

Stop tunnels with Ctrl+C. Inspect `kdev -n argocd get applications.argoproj.io`, `kdev -n lab-dev get all` and `kdev get pv`. For Go, also inspect `kdev -n lab-dev-db get all,pvc`. Verify the selected workload and project. **Retiring the shortener permanently deletes its database and links.** Retirement detaches both Applications, removes the selected workload and its tracked allow rules, and leaves the namespace default denies for Terraform. The HTTP path does not touch database storage.

```bash
python3 scripts/retire.py
```

Verify storage is gone, then [retire the platform and cluster](google-cloud.md#retire-dev-compute). Keep private credentials for retries until cleanup is verified.

**Before another Go deployment**, confirm the old database, Secrets, PVC and backing disk are gone and no restore depends on them. Only then move the entire `$dev/database/$project/identity` directory into protected storage outside Git. Bootstrap reuses existing credentials, including 90-day certificates. With no remaining database or local identity it creates a fresh set. Never rotate by moving files on an active deployment.

## Verification record

Local checks cover rendered permissions, both workload templates and guarded A → B → A changes. The [public shortener image check](https://github.com/WarriorIcon/go-url-shortener/actions/runs/49844142004) passed. Live admission, cluster permissions, traffic, scaling and teardown still require operator verification.

<details>
<summary>Optional · Test ingress from inside the cluster after A is healthy</summary>

Port forwarding alone cannot establish which pods can connect. In the operator terminal, use a fresh TCP connection for each check. DNS errors, connection refusals and failed exec calls are inconclusive. A timeout is consistent with filtering. Confirm the destination still has ready endpoints.

**HTTP** — This [temporary client](../deploy/checks/http-client.yaml) runs for at most five minutes. Expect a connection with the allowed label. Remove only that label from the temporary pod, allow time for policy propagation and repeat. Expect a timeout. No policy changes are required.

```bash
check_target && test "$workload" = http-service &&
  client=$(kdev create -f deploy/checks/http-client.yaml -o name) &&
  uid=$(kdev -n lab-dev get "${client:?}" -o jsonpath='{.metadata.uid}') &&
  kdev -n lab-dev wait --for=condition=Ready "$client" --timeout=4m
```

```bash
same_client() {
  [[ ${client:?} == pod/http-check-* ]] &&
    [[ $(kdev -n lab-dev get "$client" -o jsonpath='{.metadata.uid}') == "${uid:?}" ]]
}
connect_http() {
  same_client && kdev -n lab-dev exec "$client" -- python3 -c \
    'import socket; socket.create_connection(("http-service", 8080), 4).close(); print("TCP connected")'
}
connect_http && same_client && kdev -n lab-dev label "$client" app.kubernetes.io/name-
```

Run `connect_http` again after label removal. Inspect both results and remove the client, even if the test failed.

```bash
check_target && same_client && kdev -n lab-dev delete "$client"
```

**Go** — A working original link and a healthy API establish the normal route. The probe is allowed to reach the API but should time out against PostgreSQL directly.

```bash
check_target && test "$workload" = url-shortener &&
  kdev -n lab-dev exec probe -- python3 -c \
    'import socket; socket.create_connection(("postgres.lab-dev-db.svc.cluster.local", 5432), 4).close(); raise SystemExit("Unexpected PostgreSQL access")'
```

</details>

## Release inputs

For an independent HTTP service, edit [values.yaml](../deploy/http-service/values.yaml) and [release-b.yaml](../deploy/http-service/release-b.yaml) in a public fork. Choose distinct, pullable Linux image digests. Set the non-root UID, listening port and health paths. Both versions must work with those settings, a read-only filesystem and no credentials. Test your images separately. Run `helm lint deploy/http-service` and `make check` before publishing.

Prepare the published fork with `make release-ready WORKLOAD=http-service GITOPS_REPO=https://github.com/OWNER/REPO.git`. For the Go path, omit `WORKLOAD` and optionally set `IMAGE=ghcr.io/owner/go-url-shortener@sha256:…` with a full digest. Both AppProjects permit the reviewed source repository. Never put sensitive data into Helm values or public Git.

The helper writes `release.json` and `argo-install/` under [the checkout’s private profile](google-cloud.md#local-profile) (`$dev` in the session shell). After retiring an old run, archive only those two items outside Git before changing commit or workload. Never replace the lock during an active release.
