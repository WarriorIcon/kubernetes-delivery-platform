# Roll out and roll back on Cloud Run

[Bootstrap a project and migrate its state](google-cloud.md) first. This independent [Terraform root](../infra/live/dev/cloud-run/cloud_run.tf) defaults to two versions of Google's hello-app in `us-central1`. It runs without GKE, Argo CD or a VPC attachment. Keep the same Bash terminal open, review each plan privately and stop on errors. Saved plans apply immediately.

You need permission to enable APIs, manage and invoke the service, and create and act as its runtime identity. Install the [Cloud Run proxy](https://docs.cloud.google.com/sdk/gcloud/reference/run/services/proxy). Check [pricing](https://cloud.google.com/run/pricing) and set a stop time. Scaling to zero and the two-instance maximum offer no spending cap.

<details>
<summary>Use your own HTTP service</summary>

Before the first plan, create the Git-ignored `infra/live/dev/cloud-run/terraform.tfvars`. **Set both image references or omit both.** Terraform rejects a mixed sample and custom pair even for the initial stable plan. You can still change the service name, runtime account or region and use both sample images.

For your own service, replace both placeholders below with accessible, distinct image digests. See [defaults and validation](../infra/live/dev/cloud-run/variables.tf).

```hcl
service_name    = "orders"
account_id      = "orders-runtime"
region          = "us-east1"
stable_image    = "us-east1-docker.pkg.dev/PROJECT/REPOSITORY/orders@sha256:REPLACE_WITH_A"
candidate_image = "us-east1-docker.pkg.dev/PROJECT/REPOSITORY/orders@sha256:REPLACE_WITH_B"
```

Use a [Cloud Run compatible container](https://docs.cloud.google.com/run/docs/container-contract) listening on `0.0.0.0:8080`. The runtime has one CPU, 256 MiB and a new service account with no project roles. The URL is internet-reachable and requires IAM authorization. Review access to your registry. Adapt the probe below to your endpoint and response format. Require one unambiguous version identifier per successful response and compare it to the two expected builds. Keep these inputs fixed through teardown. Pass rollout decisions separately as shown below.

</details>

## Create A and verify access

From the repository root, initialize `dev/cloud-run` and define two shortcuts for this terminal. `crtf` selects the Terraform directory. `inspect` shows actual readiness and traffic. Before each apply, `--plan` checks the saved target, phase, image inputs and recorded revisions. Stop if the check fails.

```bash
source scripts/session.sh &&
  python3 -m scripts.dev init cloud-run &&
  project=$(terraform -chdir="$boot" output -raw project_id)
crtf() { terraform -chdir="${run:?}/live/dev/cloud-run" "$@"; }
inspect() { gcloud run services describe "${service:?}" "${scope[@]}" --format='yaml(status.conditions,status.latestReadyRevisionName,status.traffic)'; }
crtf state list
```

Only start at `stable` with empty state. For an existing service, compare live revisions, traffic and state before resuming. Reapplying `stable` after staging B changes the template.

```bash
python3 -m scripts.dev preflight cloud-run && crtf plan -input=false -var=phase=stable -out=stable.tfplan
```

Expect three creates. Check the API registration, account and service against your inputs (defaults `kdp-dev-run` and `kdp-dev-hello`). Verify Invoker IAM and inherited permissions.

```bash
python3 -m scripts.dev preflight cloud-run --plan stable.tfplan && crtf apply stable.tfplan &&
  service=$(crtf output -raw service_name) && region=$(crtf output -raw region) &&
  scope=(--project="${project:?}" --region="${region:?}") &&
  stable=$(crtf output -raw latest_ready_revision) && uri=$(crtf output -raw uri) &&
  inspect && gcloud run services get-iam-policy "${service:?}" "${scope[@]}" &&
  curl -sS -o /dev/null -w '%{http_code}\n' "${uri:?}"
```

Require A Ready at 100% and anonymous access denied (normally 403). Stop on public access or grants to `allUsers` or `allAuthenticatedUsers`. Record A's exact name privately.

In a **second terminal** at the repository root, start a local authenticated proxy. Anyone with access to it can invoke as you.

```bash
source scripts/session.sh && python3 -m scripts.dev preflight cloud-run &&
  project=$(terraform -chdir="$boot" output -raw project_id) &&
  service=$(terraform -chdir="$run/live/dev/cloud-run" output -raw service_name) &&
  region=$(terraform -chdir="$run/live/dev/cloud-run" output -raw region) &&
  gcloud run services proxy "${service:?}" --project="${project:?}" --region="${region:?}" --port=8085
```

## Create B with zero traffic

In terminal one, define a check for the two [hello-app versions](https://docs.cloud.google.com/kubernetes-engine/docs/how-to/load-balance-ingress). Each response must have HTTP status 200 and exactly one known version line.

```bash
probe_versions() {
  local a=0 b=0 i reply version
  for ((i=0; i<50; i++)); do
    reply=$(curl -fsS --max-time 15 -w '\n%{http_code}' http://127.0.0.1:8085/) || return 1
    [[ "$reply" == *$'\n200' ]] || return 1
    version=$(awk '/^Version:/' <<< "$reply") || return 1
    case "$version" in
      'Version: 1.0.0') ((++a)) ;;
      'Version: 2.0.0') ((++b)) ;;
      *) echo "Unexpected version response on request $((i+1))" >&2; return 1 ;;
    esac
  done
  echo "A=$a B=$b"
  case "$1" in
    stable|stage|rollback) ((a == 50)) ;;
    canary|half) ((a > 0 && b > 0)) ;;
    promote) ((b == 50)) ;;
    *) return 1 ;;
  esac
}
```

Confirm A serves every request. Plan a template update to B's digest with traffic pinned to A by name.

```bash
probe_versions stable && python3 -m scripts.dev preflight cloud-run &&
  crtf plan -input=false -var=phase=stage -var="stable_revision=${stable:?}" -out=stage.tfplan
```

Approve only an in-place update. Record B's distinct name and check its digest and Ready condition. If B fails, leave traffic on A.

```bash
python3 -m scripts.dev preflight cloud-run --plan stage.tfplan --revisions "${stable:?}" &&
  crtf apply stage.tfplan &&
  candidate=$(crtf output -raw latest_created_revision) && [[ "${candidate:?}" != "${stable:?}" ]] &&
  inspect && gcloud run revisions describe "$candidate" "${scope[@]}" --format='yaml(metadata.name,status.conditions,status.imageDigest)' &&
  probe_versions stage
```

## Shift traffic and recover

Compare the actual planned percentages and revision names with your intended split. Preflight also checks the saved traffic blocks before apply. Verify A still receives 100%. Set `phase` and repeat the next three blocks **one phase at a time**. Route 10% to B with `canary`, 50% with `half`, 100% with `promote` and 0% with `rollback`. You can go straight from canary to rollback.

```bash
phase=canary
revisions=(-var="stable_revision=${stable:?}" -var="candidate_revision=${candidate:?}")
python3 -m scripts.dev preflight cloud-run &&
  crtf plan -input=false "${revisions[@]}" -var="phase=$phase" -out="$phase.tfplan"
```

Only traffic should change. Stop on image changes, replacement or a new revision. After approval, apply and compare observed traffic with the plan.

```bash
python3 -m scripts.dev preflight cloud-run --plan "${phase:?}.tfplan" --revisions "${stable:?}" "${candidate:?}" &&
  crtf apply "$phase.tfplan" && inspect
```

Let routing settle, then sample 50 responses. Stop on any error. During a split, expect both versions. A single version is inconclusive, so inspect routing and repeat before advancing. Samples will vary from the configured split. Promotion requires only B and rollback requires only A.

```bash
probe_versions "$phase"
```

## Retire Cloud Run

Stop the proxy with Ctrl+C. These commands assume the last successful apply was `rollback`. To stop earlier, use that phase in both commands. For `stable`, omit both the revisions array and `--revisions`. For `stage`, pass only A with `-var="stable_revision=${stable:?}"` and `--revisions "${stable:?}"`. Resolve partial state first.

```bash
python3 -m scripts.dev preflight cloud-run &&
  crtf plan -destroy -input=false "${revisions[@]}" -var=phase=rollback -out=retire.tfplan
```

Expect only the service, runtime identity and API registration to leave state. Apply after approval. Confirm empty state and an absent service.

```bash
python3 -m scripts.dev preflight cloud-run --plan retire.tfplan --retire-phase rollback --revisions "${stable:?}" "${candidate:?}" &&
  crtf apply retire.tfplan &&
  crtf state list && gcloud run services list "${scope[@]}"
```

The API remains enabled. Bootstrap and any GKE resources remain. Recheck billing after usage reports settle.
