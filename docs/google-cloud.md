# Provision Google Cloud from one checkout

**Start here for a new dev project.** Steps 1–2 create a billable project and a private state bucket. Then choose GKE (steps 3–4) or [Cloud Run](cloud-run.md). Existing project or older private deployment? [Resume with its state](#resume-and-update).

Use a private, unsynced Linux directory such as `~/src` in WSL. Start Bash at the repository root on a reviewed commit. Live checks require Terraform source to match HEAD. Check the [tools](../README.md#quick-start) and Google Cloud CLI. For GKE, run `gke-gcloud-auth-plugin --version` and `make release-ready` once before spending money. Set a stop time. **Budget alerts do not cap charges.**

<details>
<summary>Access, quota and cost checks</summary>

- You need permission to create a standalone project, link billing, create and read budgets, and manage APIs, IAM and storage. Check project quota, billing currency and inherited grants. An organization may require a different parent.
- GKE needs network and cluster permissions, `iam.serviceAccounts.actAs` on the node identity and `container.clusters.connect` for [DNS access](https://docs.cloud.google.com/kubernetes-engine/docs/how-to/latest/network-isolation). Direct IP access is disabled.
- Defaults are two `e2-standard-2` workers in `us-central1-a`. Allow six vCPUs and 90 GiB of worker disks with surge, a 10 GiB database disk and an external IP. Check [GKE](https://cloud.google.com/kubernetes-engine/pricing), compute, disk, NAT, address, logging and traffic costs.
- The network uses `10.42.0.0/16`. Check for overlap. Private nodes can reach the internet via NAT. Workload policies restrict ingress only.

</details>

## 1. Prepare and review bootstrap

[Session setup](../scripts/session.sh) sets private file permissions and selects a dedicated gcloud profile and kubeconfig under `~/.local/share/kdp/dev`. It sets `$boot`, `$foundation`, `$cluster` and `$platform` to the Terraform directories in this checkout. Stop on any error.

```bash
source scripts/session.sh &&
  test ! -e "$boot/terraform.tfvars" &&
  cp "$boot/terraform.tfvars.example" "$boot/terraform.tfvars" &&
  git check-ignore -v "$boot/terraform.tfvars"
```

If the file already exists, preserve it and verify its ignore rule directly. The first login sets up the CLI and Terraform's Application Default Credentials (ADC). [Preflight](../scripts/dev.py) checks both identify the same user.

```bash
if [[ ! -e "${GOOGLE_APPLICATION_CREDENTIALS:?}" ]]; then
  env -u GOOGLE_APPLICATION_CREDENTIALS gcloud auth login --no-launch-browser --update-adc
fi && python3 -m scripts.dev preflight && gcloud billing accounts list --filter='open=true'
```

Edit **`infra/bootstrap/dev/terraform.tfvars`** in your editor. Replace both example IDs, match the billing currency and set a monthly alert. The [project ID](https://docs.cloud.google.com/resource-manager/docs/creating-managing-projects) must be globally unique and permanent. The display name can change.

```bash
python3 -m scripts.dev preflight &&
  terraform -chdir="$boot" init -input=false -lockfile=readonly &&
  terraform -chdir="$boot" validate &&
  test "$(terraform -chdir="$boot" workspace show)" = default &&
  terraform -chdir="$boot" plan -input=false -out=bootstrap.tfplan
```

**Review before every apply.** Expect six creates only. Check the project, three APIs, state bucket and budget. Replay with `terraform -chdir="$boot" show bootstrap.tfplan`. Keep plans and output private, including billing IDs. Saved plans execute immediately. Re-plan after changes or delays.

```bash
python3 -m scripts.dev preflight && terraform -chdir="$boot" apply bootstrap.tfplan
```

## 2. Migrate bootstrap state

The bucket now exists. Confirm the project, billing link, budget recipients and bucket ownership. Check for unexpected [default service account grants](https://docs.cloud.google.com/compute/docs/access/service-accounts#default_service_account). Record the six local state addresses. Stop on existing objects, permission errors or mismatches.

```bash
python3 -m scripts.dev preflight &&
  project=$(terraform -chdir="$boot" output -raw project_id) &&
  bucket=$(terraform -chdir="$boot" output -raw state_bucket) &&
  gcloud config set project "${project:?}" &&
  gcloud projects describe "$project" &&
  gcloud billing projects describe "$project" &&
  terraform -chdir="$boot" state list &&
  gcloud storage buckets describe "gs://${bucket:?}" &&
  gcloud storage ls "gs://$bucket/"
```

Back up the local `terraform.tfstate` in a private location outside Git. Activate the [GCS backend](../infra/bootstrap/dev/backend.tf.example) once. Confirm Terraform's copy prompt only for the verified empty bucket.

```bash
python3 -m scripts.dev preflight &&
  test ! -e "$boot/backend.gcs.tf" &&
  cp "$boot/backend.tf.example" "$boot/backend.gcs.tf" &&
  terraform -chdir="$boot" init -migrate-state -lockfile=readonly -backend-config="bucket=${bucket:?}" &&
  gcloud storage objects describe "gs://$bucket/dev/bootstrap/default.tfstate" --format='value(name)' &&
  terraform -chdir="$boot" state list &&
  python3 -m scripts.dev preflight &&
  terraform -chdir="$boot" plan -input=false -detailed-exitcode
```

Require matching addresses and **No changes** (exit 0). Preserve local backups until verified. For [Cloud Run](cloud-run.md), skip the remaining GKE steps.

## 3. GKE foundation and cluster

Review the [cluster defaults and optional overrides](../infra/live/dev/cluster/README.md#choose-gke-placement). The cluster root owns worker sizing and location. Bootstrap supplies only the project and state bucket.

`init` checks the identity, bucket, state prefix and default workspace, runs `terraform init`, and passes the required outputs to each root in ignored `upstream.auto.tfvars.json`. You approve each plan.

```bash
python3 -m scripts.dev init foundation &&
  terraform -chdir="$foundation" plan -input=false -out=foundation.tfplan
```

Check seven APIs, one node service account and one `roles/container.defaultNodeServiceAccount` grant. Apply, then allow IAM to propagate.

```bash
python3 -m scripts.dev preflight foundation && terraform -chdir="$foundation" apply foundation.tfplan
```

```bash
python3 -m scripts.dev init cluster &&
  terraform -chdir="$cluster" plan -input=false -out=cluster.tfplan
```

**Compute charges start here.** Review VPC, subnet, router, NAT, cluster and workers. Check zone, identity, disks and surge. This disposable cluster disables deletion protection. Keep placement unchanged through teardown.

```bash
python3 -m scripts.dev preflight cluster --plan cluster.tfplan && terraform -chdir="$cluster" apply cluster.tfplan
```

## 4. Apply the Kubernetes baseline

Connect to the cluster's DNS endpoint. The platform helper compares the named context with the live GKE endpoint. Expect two Ready workers by default.

```bash
python3 -m scripts.dev preflight cluster &&
  project=$(terraform -chdir="$boot" output -raw project_id) &&
  zone=$(terraform -chdir="$cluster" output -raw location) &&
  gcloud container clusters get-credentials kdp-dev --dns-endpoint --project "${project:?}" --zone "${zone:?}" &&
  python3 -m scripts.dev init platform &&
  kubectl --kubeconfig="$dev/kubeconfig" --context="gke_${project}_${zone}_kdp-dev" get nodes &&
  terraform -chdir="$platform" plan -input=false -out=platform.tfplan
```

Review 15 managed objects in `lab-dev` and `lab-dev-db`, including adoption of their default service accounts. Verify restricted pod security, quotas and ingress rules for probe → API → database and migration → database.

```bash
python3 -m scripts.dev preflight platform --plan platform.tfplan &&
  terraform -chdir="$platform" apply platform.tfplan
```

[Install Argo CD and deploy](delivery.md#install-argo-cd), then return here for cleanup.

## Retire dev compute

[Retire the workload](delivery.md#retire-the-workload) first. Namespace deletion can destroy data. Check claims, disks and external services because [GKE can retain disks](https://docs.cloud.google.com/kubernetes-engine/docs/how-to/deleting-a-cluster). Keep the cluster reachable until platform state is empty.

```bash
python3 -m scripts.dev preflight platform &&
  terraform -chdir="$platform" plan -destroy -input=false -out=retire.tfplan
```

Expect only the two workload namespaces and their baseline. After approval, recheck the target and workload inventory.

```bash
python3 -m scripts.dev preflight platform --plan retire.tfplan &&
  terraform -chdir="$platform" apply retire.tfplan && terraform -chdir="$platform" state list
```

Confirm empty platform state and no workloads before planning cluster teardown. If platform setup never began, verify the absent prefix against the bucket and check live inventory first.

```bash
python3 -m scripts.dev preflight cluster &&
  terraform -chdir="$cluster" plan -destroy -input=false -out=retire.tfplan
```

Review the cluster, workers and networking. Apply only after approval.

```bash
python3 -m scripts.dev preflight cluster --plan retire.tfplan &&
  terraform -chdir="$cluster" apply retire.tfplan && terraform -chdir="$cluster" state list
```

Confirm empty state. Check GKE, VMs, disks, addresses, forwarding rules, NAT and billing. The project, budget, foundation and state bucket remain. [Retire Cloud Run separately](cloud-run.md#retire-cloud-run). Back up state outside the project before removing project or bucket protections.

<details>
<summary>Resume, recover or rebuild</summary>

## Resume and update

Run `source scripts/session.sh` at the reviewed root in each terminal. If bootstrap previously exposed a `gke` output, follow the [cluster upgrade notes](../infra/live/dev/cluster/README.md#upgrade-from-bootstrap-settings) before planning. Keep the original inputs and backend. Never repeat bootstrap from empty state for an existing project. For an older deployment, preserve its entire directory and establish which state is authoritative before changing anything.

For a known migrated project in a fresh checkout, restore your ignored `terraform.tfvars` and dedicated profile, copy `backend.tf.example` to `backend.gcs.tf`, then run `python3 -m scripts.dev preflight && terraform -chdir="$boot" init -lockfile=readonly -backend-config="bucket=${bucket:?}"` with the verified bucket name. Check workspace, project and state inventory before planning. For partial applies or interrupted migration, preserve all copies and reconcile state with cloud inventory first.

Restore any custom `infra/live/dev/cluster/terraform.tfvars` before initializing the cluster. Reconnect only the layers that already exist. Check the expected state objects first. For GKE, run `python3 -m scripts.dev init foundation`, then `python3 -m scripts.dev init cluster`. With a live cluster, fetch credentials as in step 4 and run `python3 -m scripts.dev init platform`. For Cloud Run, use `python3 -m scripts.dev init cloud-run`. Inspect each root with `terraform -chdir=... state list` before teardown. Stop if a known resource is missing from state.

For [ADC quota errors](https://docs.cloud.google.com/docs/authentication/troubleshoot-adc), use only an authorized quota project with `serviceusage.services.use`. Resolve missing permissions before retrying.

## Rebuild a retired cluster

Recreate the same cluster in the same zone. After fetching credentials in step 4, if only the endpoint changed, verify empty remote platform state and exclusive access. Run `python3 -m scripts.dev refresh-platform` before `init platform`. Review a fresh plan. Stop on missing, unreadable or nonempty state.

</details>

## Before publishing

**`git clean -xfd` can delete your ignored inputs and local state.** Never force-add them. Review `git diff --cached` privately, run `gitleaks git --pre-commit --staged --redact`, then check outgoing commits and run `make pre-push` after committing. Scanners can miss identifiers. Public CI runs after upload.
