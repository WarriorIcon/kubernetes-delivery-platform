# Roll out and roll back on Cloud Run

[Bootstrap a project and migrate its state](google-cloud.md) first. This independent [Terraform root](../infra/live/dev/cloud-run/main.tf) runs two versions of Google's hello-app in `us-central1`. No GKE cluster is required. Keep the same Bash terminal open, review each plan privately and stop on errors. Saved plans apply immediately.

You need permission to enable APIs, manage and invoke the service, and create and act as its runtime identity. Install the [Cloud Run proxy](https://docs.cloud.google.com/sdk/gcloud/reference/run/services/proxy). Check [pricing](https://cloud.google.com/run/pricing) and set a stop time. Scaling to zero and the two-instance maximum offer no spending cap.

## Create A and verify access

From the repository root, initialize `dev/cloud-run` and define two shortcuts for this terminal. `crtf` selects the Terraform directory. `inspect` shows actual readiness and traffic.

```bash
source scripts/session.sh &&
  python3 -m scripts.dev init cloud-run &&
  project=$(terraform -chdir="$boot" output -raw project_id) &&
  scope=(--project="${project:?}" --region=us-central1)
crtf() { terraform -chdir="${run:?}/live/dev/cloud-run" "$@"; }
inspect() { gcloud run services describe kdp-dev-hello "${scope[@]}" --format='yaml(status.conditions,status.latestReadyRevisionName,status.traffic)'; }
crtf state list
```

Only start at `stable` with empty state. For an existing service, compare live revisions, traffic and state before resuming. Reapplying `stable` after staging B changes the template.

```bash
python3 -m scripts.dev preflight cloud-run && crtf plan -input=false -var=phase=stable -out=stable.tfplan
```

Expect three creates. Check the API registration, `kdp-dev-run` identity and `kdp-dev-hello` service. The internet-reachable endpoint requires Invoker IAM. Check inherited permissions too.

```bash
python3 -m scripts.dev preflight cloud-run && crtf apply stable.tfplan &&
  stable=$(crtf output -raw latest_ready_revision) && uri=$(crtf output -raw uri) &&
  inspect && gcloud run services get-iam-policy kdp-dev-hello "${scope[@]}" &&
  curl -sS -o /dev/null -w '%{http_code}\n' "${uri:?}"
```

Require A Ready at 100% and anonymous access denied (normally 403). Stop on public access or grants to `allUsers` or `allAuthenticatedUsers`. Record A's exact name privately.

In a **second terminal** at the repository root, start a local authenticated proxy. Anyone with access to it can invoke as you.

```bash
source scripts/session.sh && python3 -m scripts.dev preflight cloud-run &&
  project=$(terraform -chdir="$boot" output -raw project_id) &&
  gcloud run services proxy kdp-dev-hello --project="${project:?}" --region=us-central1 --port=8085
```

## Create B with zero traffic

Back in terminal one, expect `Version: 1.0.0`. Plan a template update to the 2.0 digest with traffic pinned to A by name.

```bash
curl -fsS http://127.0.0.1:8085/ && python3 -m scripts.dev preflight cloud-run &&
  crtf plan -input=false -var=phase=stage -var="stable_revision=${stable:?}" -out=stage.tfplan
```

Approve only an in-place update. Record B's distinct name and check its digest and Ready condition. If B fails, leave traffic on A.

```bash
python3 -m scripts.dev preflight cloud-run && crtf apply stage.tfplan &&
  candidate=$(crtf output -raw latest_created_revision) && [[ "${candidate:?}" != "${stable:?}" ]] &&
  inspect && gcloud run revisions describe "$candidate" "${scope[@]}" --format='yaml(metadata.name,status.conditions,status.imageDigest)'
```

## Shift traffic and recover

Verify A still receives 100%. Set `phase` and repeat the next three blocks **one phase at a time**. Route 10% to B with `canary`, 50% with `half`, 100% with `promote` and 0% with `rollback`. You can go straight from canary to rollback.

```bash
phase=canary
revisions=(-var="stable_revision=${stable:?}" -var="candidate_revision=${candidate:?}")
python3 -m scripts.dev preflight cloud-run &&
  crtf plan -input=false "${revisions[@]}" -var="phase=$phase" -out="$phase.tfplan"
```

Only traffic should change. Stop on image changes, replacement or a new revision. After approval, apply and compare observed traffic with the plan.

```bash
python3 -m scripts.dev preflight cloud-run && crtf apply "${phase:?}.tfplan" && inspect
```

Let routing settle, then sample 50 responses. Expect 50 version lines and no HTTP errors. Small samples can vary from the configured split. After rollback, all responses should be 1.0.0 from the original A.

```bash
( set -eo pipefail
  for i in {1..50}; do curl -fsS --max-time 15 http://127.0.0.1:8085/ || exit 1; done |
    awk '/^Version:/ {print $2}' | sort | uniq -c
)
```

## Retire Cloud Run

Stop the proxy with Ctrl+C. After rollback, check the project and review a deletion plan. If stopping earlier, use the same phase and revision inputs as your last successful apply. Resolve partial state first.

```bash
python3 -m scripts.dev preflight cloud-run &&
  crtf plan -destroy -input=false "${revisions[@]}" -var=phase=rollback -out=retire.tfplan
```

Expect only the service, runtime identity and API registration to leave state. Apply after approval. Confirm empty state and an absent service.

```bash
python3 -m scripts.dev preflight cloud-run && crtf apply retire.tfplan &&
  crtf state list && gcloud run services list "${scope[@]}"
```

The API remains enabled. Bootstrap and any GKE resources remain. Recheck billing after usage reports settle.
