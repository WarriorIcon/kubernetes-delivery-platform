# Roll out and roll back on GKE

Start after [provisioning GKE](google-cloud.md). Stay in the platform repository root. Stop on any error. The [Application](../deploy/argocd/application.yaml) selects a directory at a fixed commit. Argo CD reconciles its Deployment and Service. Kubernetes replaces the pods. The database stays in place.

## Install Argo CD

Use a fresh, dedicated cluster. [Session helpers](../scripts/cluster.sh) verify the account, cluster and generated files. `kdev` is kubectl with the verified kubeconfig, context and server. Check the target, Git SHA, image digest and `lab-dev` destination.

```bash
source scripts/cluster.sh && kdev get nodes && cat "$argo/application.yaml"
```

Inspect the [dev values](../deploy/argocd/values-dev.yaml) with `make chart-template | less` and press `q` to exit. The [installer](../scripts/install-argo.sh) verifies the chart checksum and checks its rendered permissions. It creates the three pinned CRDs, [scoped access](../deploy/argocd/access.yaml) and cluster registration with kubectl, installs the controllers with Helm, then creates the [AppProject](../deploy/argocd/project.yaml). Run it once.

```bash
make argo-install
```

<details>
<summary>Open the optional dashboard or diagnose a partial install</summary>

In a second terminal run `source scripts/cluster.sh && kdev -n argocd port-forward --address=127.0.0.1 svc/argocd-server 8443:443`. Open https://127.0.0.1:8443. Follow the [admin login procedure](https://argo-cd.readthedocs.io/en/stable/getting_started/) privately with `kdev`. Rotate the password and remove the initial password Secret. Close the tunnel with Ctrl+C.

If installation stops, check `helm status argocd -n argocd --kubeconfig "$KUBECONFIG" --kube-context "$ctx" --kube-apiserver "$server"`. Inspect `kdev get crd` and `kdev -n argocd get deploy,sts,svc,pods`. Compare the [install steps](../scripts/install-argo.sh) with the resources you created. Resume only missing steps on your dedicated cluster. Never force ownership of existing resources. Keep the dashboard private.

</details>

## Deploy A

[Database bootstrap](../scripts/database.py) creates TLS credentials, a PostgreSQL StatefulSet and a migration Job. Check that the claim is Bound and the Job completed. The [probe](../deploy/probe/client.py) runs inside the cluster.

```bash
python3 scripts/database.py bootstrap &&
  kdev -n lab-dev-db get sts,pvc,job &&
  kdev -n lab-dev create -k deploy/probe &&
  kdev -n lab-dev wait --for=condition=Ready pod/probe --timeout=150s
```

Recheck the migration against the current disk and digest. Create the Application only when both resource names are free. At each step `wait_release` checks the compared path, commit, sync, health and rollout. Confirm two Ready replicas with the expected label and image.

```bash
check_target && python3 scripts/database.py verify &&
  existing=$(kdev -n lab-dev get deployment/url-shortener service/url-shortener --ignore-not-found -o name) &&
  test -z "$existing" && kdev create -f "$argo/application.yaml" && wait_release a
```

Seed **one** link. Keep this terminal open. `check_link` verifies the same volume, redirect and destination policy. Expect 307 and 422.

```bash
claim=$(kdev -n lab-dev-db get pvc data-postgres-0 -o jsonpath='{.metadata.uid}') &&
  original=$(kdev -n lab-dev exec probe -- python3 /probe/client.py seed) &&
  echo "$original" && check_link a
```

## Promote and roll back

In **terminal two**, paste the original `/r/…` path. Wait for the first progress report.

```bash
source scripts/cluster.sh && read -r -p 'Original path: ' original &&
  kdev -n lab-dev exec probe -- python3 -u /probe/client.py watch "${original:?}" --seconds 900
```

In **terminal one**, review `$argo/promote.yaml`. The patch verifies the expected owner, project, destination and source before selecting B. Expect **307 and 201**.

```bash
check_target && kdev -n argocd patch "$app" --type=json --patch-file "$argo/promote.yaml" &&
  wait_release b && check_link b
```

Roll back by restoring A in Argo CD. Direct Deployment edits can be reversed by self-healing. Expect **307 and 422**. Both releases use the same binary.

```bash
check_target && kdev -n argocd patch "$app" --type=json --patch-file "$argo/rollback.yaml" &&
  wait_release a && check_link a
```

If B fails, inspect `kdev -n argocd describe "$app"` and events. Once no sync is active, restore A even if the probe failed. Never bypass a rejected patch or reseed the link. Record the final request count, failures, duration and p95. Report only the measured interval.

## Retire the workload

Stop the tunnel. Inspect `kdev -n argocd get applications.argoproj.io`, `kdev -n lab-dev get all`, `kdev -n lab-dev-db get all,pvc` and `kdev get pv`. **Cleanup permanently deletes the demo links.** Confirm the dev project ID when prompted.

```bash
python3 scripts/retire.py
```

Verify the disk is gone. [Retire the platform and cluster](google-cloud.md#retire-dev-compute). Argo CD leaves with the cluster. Preserve database credentials for retries until retirement is verified.

## Verification record

The [public image check](https://github.com/WarriorIcon/go-url-shortener/actions/runs/49844142004) passed. The dev project and state bucket were provisioned on Google Cloud. Migration to GCS was followed by a no-change plan. Local checks cover Helm rendering, namespace permissions and guarded A → B → A patches. Live GKE delivery, traffic measurements and cleanup remain unverified.

<details>
<summary>Use a public fork or a new release</summary>

From a published commit, run `make release-ready GITOPS_REPO=https://github.com/OWNER/REPO.git IMAGE=ghcr.io/OWNER/go-url-shortener@sha256:…` with the lowercase image owner and complete Linux amd64 digest. The helper verifies the [pinned downloads](../deploy/argocd/upstream.yaml) and writes `release.json` and `argo-install/` under `~/.local/share/kdp/dev/`. Keep HEAD fixed during the rollout. After retiring an old run, archive only those two items outside Git before preparing a different release.

</details>
