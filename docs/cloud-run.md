# Roll out and roll back on Cloud Run

Use two digest-pinned versions of Google's [hello-app](https://docs.cloud.google.com/kubernetes-engine/docs/how-to/load-balance-ingress)
to observe which revision serves an HTTP request. The [dev root](../infra/live/dev/cloud-run/main.tf)
owns traffic and the container template separately. It needs only the
[shared project and migrated GCS state](google-cloud.md#2-migrate-bootstrap-state).
No GKE cluster, VPC connector, database or GitHub credentials are required.

| Phase | Template | Requests to A | Requests to B | Decision |
| --- | --- | ---: | ---: | --- |
| `stable` | 1.0 | 100% | — | Create A once and record its name |
| `stage` | 2.0 | 100% | 0% | Confirm that B is ready before exposing it |
| `canary` | 2.0 | 90% | 10% | Look for errors and verify response versions |
| `half` | 2.0 | 50% | 50% | Compare both revisions |
| `promote` | 2.0 | 0% | 100% | Confirm only B receives new requests |
| `rollback` | 2.0 | 100% | 0% | Return traffic to the original A |

## Prepare the private root

Check that the [Cloud Run proxy component](https://docs.cloud.google.com/sdk/docs/install-sdk)
is installed alongside the Google Cloud CLI. The Debian package is
`google-cloud-cli-cloud-run-proxy`. Complete steps 1 and 2 in the
[dev guide](google-cloud.md) once. Keep the same private Bash session,
ADC and `umask 077`. Stop on errors.
Confirm permission to enable APIs, manage a service and its dedicated
runtime account, act as that account and invoke the service. Check
[pricing](https://cloud.google.com/run/pricing) and set a stop time.
The service can scale to zero. Its [two-instance maximum](https://docs.cloud.google.com/run/docs/configuring/max-instances)
can be exceeded briefly. It does not cap charges.

Initialize from any directory. The private helper verifies that the CLI
and ADC use the same account, then runs `terraform init` for this root.
Each `preflight` rechecks the account, inputs, backend and workspace.
Review each saved Terraform plan privately before applying it.

```bash
python3 "${run:?}/dev.py" init cloud-run &&
  project=$(terraform -chdir="$run/bootstrap/dev" output -raw project_id) &&
  printf 'Project: %s\n' "${project:?}" &&
  terraform -chdir="$run/live/dev/cloud-run" workspace show &&
  terraform -chdir="$run/live/dev/cloud-run" state list
```

Verify the project, `default` workspace and `dev/cloud-run` prefix.
For a fresh deployment expect no managed resources. If the service
already exists, inspect its state, revision names and actual traffic
before resuming. Reapplying `stable` after B exists changes the template.

## Create A and verify access

```bash
python3 "${run:?}/dev.py" preflight cloud-run &&
  terraform -chdir="$run/live/dev/cloud-run" plan -input=false -var=phase=stable -out=stable.tfplan &&
  terraform -chdir="$run/live/dev/cloud-run" show stable.tfplan
```

Expect three creates in dev. Review the Cloud Run API registration,
`kdp-dev-run` service account and `kdp-dev-hello` service in `us-central1`.
The [module](../infra/modules/cloud-run/) requires Invoker IAM on an
internet-reachable endpoint. It grants no public access or runtime roles.
Check inherited project permissions too. Apply only the approved plan.
Saved plans run immediately.

```bash
python3 "${run:?}/dev.py" preflight cloud-run &&
  terraform -chdir="$run/live/dev/cloud-run" apply stable.tfplan
```

Allow time for API activation and IAM propagation after creation.

```bash
inspect_service() {
  gcloud run services describe "${service:?}" "${scope[@]}" \
    --format='yaml(status.conditions,status.latestCreatedRevisionName,status.latestReadyRevisionName,status.traffic)'
}
python3 "${run:?}/dev.py" preflight cloud-run &&
  service=$(terraform -chdir="$run/live/dev/cloud-run" output -raw service_name) &&
  region=$(terraform -chdir="$run/live/dev/cloud-run" output -raw region) &&
  stable=$(terraform -chdir="$run/live/dev/cloud-run" output -raw latest_ready_revision) &&
  uri=$(terraform -chdir="$run/live/dev/cloud-run" output -raw uri) &&
  scope=(--project="${project:?}" --region="${region:?}") &&
  inspect_service &&
  gcloud run services get-iam-policy "$service" "${scope[@]}" &&
  curl --silent --show-error --output /dev/null --write-out '%{http_code}\n' "${uri:?}"
```

Verify A is Ready and serving 100%. The anonymous request should be
denied (normally 403). Stop if it succeeds or if effective invoker access
includes `allUsers` or `allAuthenticatedUsers`. Save the exact A name
privately before changing the template.

In a **second local terminal**, use the same private configuration to run
the [authenticated proxy](https://docs.cloud.google.com/sdk/gcloud/reference/run/services/proxy).
Keep port 8085 local. Anyone who can use the proxy can invoke as you.

```bash
umask 077
dev="$HOME/.local/share/kdp/dev"
run="$dev/infra"
export CLOUDSDK_CONFIG="$dev/gcloud"
export KUBECONFIG="$dev/kubeconfig"
export GOOGLE_APPLICATION_CREDENTIALS="$CLOUDSDK_CONFIG/application_default_credentials.json"
python3 "$run/dev.py" preflight cloud-run &&
  project=$(terraform -chdir="$run/bootstrap/dev" output -raw project_id) &&
  gcloud run services proxy kdp-dev-hello --project="${project:?}" --region=us-central1 --port=8085
```

Back in the first terminal, expect `Version: 1.0.0` from
`curl -fsS http://127.0.0.1:8085/`. Continue in that terminal.

## Create B with zero traffic

```bash
python3 "${run:?}/dev.py" preflight cloud-run &&
  terraform -chdir="$run/live/dev/cloud-run" plan -input=false -var=phase=stage \
    -var="stable_revision=${stable:?}" -out=stage.tfplan &&
  terraform -chdir="$run/live/dev/cloud-run" show stage.tfplan
```

Check that the new template uses the 2.0 digest and traffic is pinned
to A by name. Expect an in-place service update. After approval, apply
and capture the newly created name even if the latest ready revision
still reports A.

```bash
python3 "${run:?}/dev.py" preflight cloud-run &&
  terraform -chdir="$run/live/dev/cloud-run" apply stage.tfplan &&
  candidate=$(terraform -chdir="$run/live/dev/cloud-run" output -raw latest_created_revision) &&
  inspect_service &&
  gcloud run revisions describe "${candidate:?}" "${scope[@]}" \
    --format='yaml(metadata.name,status.conditions,status.imageDigest)'
```

Wait for B's Ready condition, confirm its digest and verify A still
receives 100%. If B fails, leave traffic on A and investigate. Persist
the two distinct names once in a private, explicitly selected input file.

```bash
[[ "${stable:?}" != "${candidate:?}" ]] && (
  set -o noclobber
  printf 'stable_revision = "%s"\ncandidate_revision = "%s"\n' "$stable" "$candidate" \
    > "${run:?}/live/dev/cloud-run/rollout.tfvars"
)
```

If this file already exists, verify both values against the live revisions.
Terraform loads `upstream.auto.tfvars.json` automatically. Each command
below selects `rollout.tfvars` explicitly.

## Shift traffic and recover

Choose **one phase at a time**. Start with `canary`, inspect traffic, then
repeat for `half`, `promote` and `rollback`. For a failed canary or a short
demonstration, go directly from `canary` to `rollback`. Keep the same two
revision names throughout.

```bash
phase=canary &&
python3 "${run:?}/dev.py" preflight cloud-run &&
  terraform -chdir="$run/live/dev/cloud-run" plan -input=false \
    -var-file=rollout.tfvars -var="phase=$phase" -out="$phase.tfplan" &&
  terraform -chdir="$run/live/dev/cloud-run" show "$phase.tfplan"
```

Only routing should change. Stop on an unexpected image, replacement or
new revision. After approval, apply and compare the requested split with
the service's actual traffic.

```bash
python3 "${run:?}/dev.py" preflight cloud-run &&
  terraform -chdir="$run/live/dev/cloud-run" apply "${phase:?}.tfplan" &&
  terraform -chdir="$run/live/dev/cloud-run" output traffic &&
  inspect_service
```

Allow time for [traffic changes](https://docs.cloud.google.com/run/docs/rollouts-rollbacks-traffic-migration)
to settle. Sample responses after each change.

```bash
(
  set -eo pipefail
  for i in {1..50}; do
    curl -fsS --max-time 15 http://127.0.0.1:8085/
  done | awk '/^Version:/ {print $2}' | sort | uniq -c
)
```

Expect 50 version lines in total and no HTTP errors. A small sample can
differ from the configured ratio. Compare the observed versions with the
service's actual split before advancing. After rollback verify all new
requests return 1.0.0, the original A receives 100% and B remains available.

## Retire Cloud Run

Stop the proxy with Ctrl+C. Check the private root, project, state and
last applied phase. After rollback, review a separate deletion plan.

```bash
python3 "${run:?}/dev.py" preflight cloud-run &&
  terraform -chdir="$run/live/dev/cloud-run" plan -destroy -input=false \
    -var-file=rollout.tfvars -var=phase=rollback -out=retire.tfplan &&
  terraform -chdir="$run/live/dev/cloud-run" show retire.tfplan
```

For an earlier stop, pass the same phase and revision inputs used by the
last successful apply. Inspect partial state after any failed operation.
Expect only the service, its runtime identity and the API registration
to leave state. After approval, apply and verify the state is empty and
the service is absent.

```bash
python3 "${run:?}/dev.py" preflight cloud-run &&
  terraform -chdir="$run/live/dev/cloud-run" apply retire.tfplan &&
  terraform -chdir="$run/live/dev/cloud-run" state list &&
  gcloud run services list --project="${project:?}" --region="${region:?}"
```

The API stays enabled. Bootstrap, GKE and their state remain intact.
Recheck billing after usage reporting catches up.
