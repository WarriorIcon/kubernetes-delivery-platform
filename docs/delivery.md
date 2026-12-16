# Deliver the shortener on GKE

[Prepare](#prepare-a-release) → [Install Argo CD](#install-argo-cd) → [Deploy A](#deploy-a) → [Promote and roll back](#promote-and-roll-back) → [Retire](#retire-the-workload)

An **AppProject** limits the repository, namespace and resource kinds.
An **Application** selects a Git revision, a directory and an image.
Argo CD reads that directory and reconciles the Deployment and Service.
The operator changes the selected directory. Pushing to main cannot by
itself move this release.

## Prepare a release

Use Bash on Linux or WSL, [local prerequisites](../README.md#quick-start)
and kubectl 1.36 with multiple wait conditions. Install the Google Cloud CLI
and [GKE auth plugin](https://docs.cloud.google.com/kubernetes-engine/docs/how-to/cluster-access-for-kubectl)
before provisioning. Use a clean, reviewed checkout.
Run blocks in order. Stop on any failure. Keep terminal output private.

The first publisher runs the [shortener workflow](https://github.com/WarriorIcon/go-url-shortener/actions)
on reviewed main using **publish**. Review all package versions before
[making the package public](https://docs.github.com/en/packages/learn-github-packages/configuring-a-packages-access-control-and-visibility).
This is irreversible. Run **verify-public** with the digest. Other operators
only need the full verified `ghcr.io/OWNER/go-url-shortener@sha256:…` reference.

From the platform root, export once. Skip `make prepare-dev` if this exact
commit is already exported. Never replace a directory with live state.

```bash
git status -sb &&
  kubectl version --client &&
  gcloud version &&
  gke-gcloud-auth-plugin --version &&
  make check &&
  make prepare-dev
dev="$HOME/.local/share/kdp/dev"
run="$dev/infra"
test "$(git rev-parse HEAD)" = "$(cat "$run/SOURCE_COMMIT")" &&
  read -r -p 'Full GHCR image reference: ' IMAGE &&
  make release-ready IMAGE="${IMAGE:?}"
```

For a public fork, pass `GITOPS_REPO=https://github.com/OWNER/REPO.git` to
`make release-ready`. Compare the printed commit and digest with the approved
build. The helper checks the public Git files, anonymous registry manifest
and [pinned Argo CD files](../deploy/argocd/upstream.yaml). It renders YAML
under the private run directory. It has no Kubernetes access.

**Now follow [Google Cloud setup](google-cloud.md#1-prepare-and-review-bootstrap)**
through the platform apply, skipping the export you just completed.
Return here with a fresh, dedicated cluster. Budget time for cleanup.

## Select the cluster

Run in each terminal. The preflight verifies the Google identities, state
backend, platform inputs and live cluster endpoint. Compare the project,
zone and server with the cluster you just created.

```bash
umask 077
dev="$HOME/.local/share/kdp/dev"
run="$dev/infra"
argo="$run/argo-install"
app=applications.argoproj.io/url-shortener
export CLOUDSDK_CONFIG="$dev/gcloud"
export GOOGLE_APPLICATION_CREDENTIALS="$CLOUDSDK_CONFIG/application_default_credentials.json"
export KUBECONFIG="$dev/kubeconfig"

python3 "$run/dev.py" preflight platform &&
  project=$(terraform -chdir="$run/bootstrap/dev" output -raw project_id) &&
  zone=$(terraform -chdir="$run/live/dev/cluster" output -raw location) &&
  ctx="gke_${project:?}_${zone:?}_kdp-dev" &&
  server=$(kubectl --kubeconfig="$KUBECONFIG" --context="${ctx:?}" config view --minify -o jsonpath='{.clusters[0].cluster.server}') &&
  printf '%s\n' "$ctx" "${server:?}"
```

Define this short Bash function only after confirming the output.
`kdev` means kubectl with the three target flags shown below. It lives
only in this shell. Repeat setup after any change of credentials or cluster.

```bash
kdev() {
  kubectl --kubeconfig="${KUBECONFIG:?}" --context="${ctx:?}" --server="${server:?}" "$@"
}
kdev get nodes &&
  kdev get storageclass standard-rwo
```

Expect two Ready nodes with the default settings. Check for the disk
storage class. Stop if either check fails.

## Install Argo CD

Review the repository, revision, destination and image. Never apply the
unresolved template from Git or the entire download directory.

```bash
(cd "$argo" && sha256sum -c SHA256SUMS) &&
  cat "$argo/project.yaml" "$argo/application.yaml"
```

Create the control namespace and three cluster-wide resource definitions.
They teach Kubernetes about Applications, AppProjects and ApplicationSets.

```bash
python3 "$run/dev.py" preflight platform &&
  (cd "$argo" && sha256sum -c SHA256SUMS) &&
  kdev create namespace argocd &&
  kdev create -f "$argo/application-crd.yaml" \
    -f "$argo/applicationset-crd.yaml" -f "$argo/appproject-crd.yaml" &&
  kdev wait --for=condition=Established --timeout=90s \
    crd/{applications,applicationsets,appprojects}.argoproj.io
```

Install the [namespace-scoped controllers](https://argo-cd.readthedocs.io/en/stable/operator-manual/installation/).
The [Roles](../deploy/argocd/access.yaml) allow the controller to write
Deployments and Services in `lab-dev`. The [cluster registration](../deploy/argocd/cluster.yaml)
uses its in-cluster identity. Tracking annotations identify the app at
teardown. Review secret mounts carefully. A Deployment writer can run
pods that use the namespace's credentials.

```bash
kdev create -f "$run/deploy/argocd/access.yaml" &&
  kdev create -f "$run/deploy/argocd/cluster.yaml" &&
  kdev -n argocd create -f "$argo/namespace-install.yaml" &&
  kdev -n argocd patch configmap argocd-cm --type=merge \
    -p '{"data":{"resource.respectRBAC":"normal","application.resourceTrackingMethod":"annotation"}}' &&
  kdev create -f "$argo/project.yaml"
```

```bash
kdev -n argocd get pods &&
  kdev -n argocd rollout status deployment/argocd-redis --timeout=4m &&
  kdev -n argocd rollout status deployment/argocd-repo-server --timeout=4m &&
  kdev -n argocd rollout status deployment/argocd-server --timeout=4m &&
  kdev -n argocd rollout status statefulset/argocd-application-controller --timeout=4m
```

**Partial setup.** If creation reports an existing resource, stop.
Compare `kdev get crd` and `kdev -n argocd get deploy,sts,svc` with the
verified inputs. Continue only for resources you created here. For a
partial upstream install in your own fresh namespace, run
`kdev -n argocd apply --server-side -f "$argo/namespace-install.yaml"`
after checking hashes, then resume at the ConfigMap patch. Never force
ownership or delete existing CRDs to retry.

**Dashboard.** In a second [prepared terminal](#select-the-cluster) run

```bash
kdev -n argocd port-forward --address=127.0.0.1 svc/argocd-server 8443:443
```

Open https://127.0.0.1:8443. Follow the [initial admin procedure](https://argo-cd.readthedocs.io/en/stable/getting_started/)
privately using the same target flags. Change the password and remove the
initial password Secret. Close the tunnel with Ctrl+C. No public ingress
or local Argo CD CLI is needed.

## Deploy A

Review [PostgreSQL](../deploy/database/postgres.yaml) and the [migration Job](../deploy/database/migrate.yaml).
The bootstrap creates private TLS credentials and a single database
StatefulSet. It binds the migration to the image digest and current
volume claim UID. Look for a Bound claim, Ready database and completed Job.

```bash
python3 "$run/scripts/database.py" bootstrap &&
  kdev -n lab-dev-db get sts,pods,pvc,job &&
  kdev -n lab-dev create -k "$run/deploy/probe" &&
  kdev -n lab-dev wait --for=condition=Ready pod/probe --timeout=150s
```

Create the Application only if both API names are free. An existing
Deployment or Service requires investigation. Expect creation confirmation.

```bash
python3 "$run/scripts/database.py" verify &&
  (cd "$argo" && sha256sum -c SHA256SUMS) &&
  existing=$(kdev -n lab-dev get deployment/url-shortener service/url-shortener --ignore-not-found -o name) &&
  test -z "$existing" &&
  kdev create -f "$argo/application.yaml" &&
  phase=a
```

## Verify each transition

The first create sets `phase=a`. The promotion and rollback commands
set it for subsequent runs. Repeat this block at A, B and restored A.
Both overlays share a commit, so wait for the compared path too.

```bash
sha=$(cat "$run/SOURCE_COMMIT") &&
  kdev -n argocd wait "$app" --timeout=6m \
    --for="jsonpath={.status.sync.comparedTo.source.path}=deploy/shortener/${phase:?}" \
    --for="jsonpath={.status.sync.revision}=${sha:?}" \
    --for='jsonpath={.status.sync.status}=Synced' \
    --for='jsonpath={.status.health.status}=Healthy' &&
  kdev -n lab-dev rollout status deployment/url-shortener --timeout=3m &&
  kdev -n argocd get "$app" -o custom-columns='WANT:.spec.source.path,SEEN:.status.sync.comparedTo.source.path,SHA:.status.sync.revision,SYNC:.status.sync.status,HEALTH:.status.health.status,ACTIVE:.operation.sync' &&
  kdev -n lab-dev get pods -l app.kubernetes.io/name=url-shortener \
  -o custom-columns='POD:.metadata.name,READY:.status.containerStatuses[0].ready,RELEASE:.metadata.labels.app\.kubernetes\.io/version,IMAGE:.spec.containers[0].image'
```

The waits are sequential. Read the final row together. Require matching
desired and compared paths for the expected phase, the approved SHA,
**Synced**, **Healthy** and no active sync. Confirm two Ready replicas
at the expected release label and exact image digest. If a wait fails, stop. Inspect `kdev -n argocd describe "$app"` and pod events. A historical failed B
operation can remain visible after A recovers.

## Promote and roll back

**Once at A**, seed a link. Keep this terminal open. Save the path and
claim UID privately for the entire exercise.

```bash
claim=$(kdev -n lab-dev-db get pvc data-postgres-0 -o jsonpath='{.metadata.uid}') &&
  original=$(kdev -n lab-dev exec probe -- python3 /probe/client.py seed) &&
  printf '%s %s\n' "${claim:?}" "${original:?}"
```

**At every phase**, check the same claim, original redirect and current
policy. Expect 307 with the original Location and creation status
422 → 201 → 422. Never reseed to mask a failure.

```bash
test "$(kdev -n lab-dev-db get pvc data-postgres-0 -o jsonpath='{.metadata.uid}')" = "${claim:?}" &&
  kdev -n lab-dev exec probe -- python3 /probe/client.py check "${original:?}" "${phase:?}"
```

In a [second terminal](#select-the-cluster), paste only the original
`/r/…` path. Wait for the first progress report before promoting.

```bash
read -r -p 'Original /r/ path: ' original &&
  kdev -n lab-dev exec probe -- python3 -u /probe/client.py watch "${original:?}" --seconds 900
```

**Promote.** In terminal one inspect the JSON Patch first. The tests
require the expected owner label, project, destination and exact A
source. The only replacement selects B. Argo CD updates the Deployment. Kubernetes rolls the pods.

```bash
cat "$argo/promote.yaml" &&
  python3 "$run/dev.py" preflight platform &&
  (cd "$argo" && sha256sum -c SHA256SUMS) &&
  kdev -n argocd patch "$app" --type=json --patch-file "$argo/promote.yaml" &&
  phase=b
```

Repeat [verification](#verify-each-transition) and the same-link check.
If B is unhealthy, inspect the current Application and ensure no operation
is running. Restore A even if the probe fails. Never bypass a rejected patch.

**Roll back.** The inverse patch requires B and restores A at the same
SHA and digest. Direct Deployment edits can be undone by self-healing.

```bash
cat "$argo/rollback.yaml" &&
  python3 "$run/dev.py" preflight platform &&
  (cd "$argo" && sha256sum -c SHA256SUMS) &&
  kdev -n argocd patch "$app" --type=json --patch-file "$argo/rollback.yaml" &&
  phase=a
```

Repeat verification and the same-link check. Wait for the final observer
report. Record the sample period, request count, failures and p95. A
truncated run cannot establish continuity. This exercises operator-directed
configuration rollback. A binary rollout requires a new image digest.

## Retire the workload

Stop any tunnel and confirm the project, workloads and storage.

```bash
kdev -n argocd get applications.argoproj.io &&
  kdev -n lab-dev get deploy,svc,pods &&
  kdev -n lab-dev-db get sts,pods,jobs,pvc &&
  kdev get pv
```

**This permanently deletes all demo links.** Only after review, run the
guarded cleanup and type the dev project ID. It verifies ownership, detaches
the Application, deletes the workloads and waits for the disk claim and
volume to disappear.

```bash
python3 "$run/scripts/retire.py"
```

Verify the cloud disk inventory. [Retire the platform and cluster](google-cloud.md#retire-dev-compute)
in order. Argo CD and the CRDs leave with this dedicated cluster.
[Cloud Run](cloud-run.md#retire-cloud-run) has independent state.

If cleanup is interrupted, inspect what remains and retry the same guarded
procedure. A new cluster requires [endpoint verification](google-cloud.md#rebuild-a-retired-cluster).
The private database identity persists for retries. For an expired certificate,
archive it outside Git only after verifying the old database, storage and
Secrets have been retired. Never regenerate credentials against active data.

## Verification record

| Scope | Evidence |
| --- | --- |
| Offline | Rendered resources passed schema validation. Native kubectl patches restored the original Application and rejected an unexpected revision. |
| Local application | Go and PostgreSQL 18 over TLS passed 30 steady-state checks across sequential restarts. This did not test rolling updates or the PostgreSQL 17 container. |
| Live | Public image verification, GKE reconciliation, traffic readings and cloud cleanup remain to be demonstrated. |
