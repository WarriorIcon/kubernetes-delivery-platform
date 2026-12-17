# Deploy on Google Cloud

| Starting point | Start here |
| --- | --- |
| Exploring the repository | [Preview locally](../README.md#quick-start). No account, storage bucket or deployment required. |
| New project | Complete [bootstrap](#new-project) once, then choose GKE or Cloud Run. |
| Existing project | [Resume from GCS](#resume-and-update). Keep the original project and bucket. |

Run one block at a time from the repository root in Bash on a reviewed commit. Use a private, unsynced Linux checkout. Stop on errors or a target mismatch. **Check costs and review each plan. Applying a saved plan starts immediately.** Never publish inputs, plans, state or credentials.

<details>
<summary>Check permissions, quota and cost before creating resources</summary>

- You need permission to create a standalone project, link billing, create and read budgets, and manage APIs, IAM and storage. Check project quota, billing currency and inherited grants. An organization may require a different parent.
- GKE needs network and cluster permissions, `iam.serviceAccounts.actAs` on the node identity and `container.clusters.connect` for [DNS access](https://docs.cloud.google.com/kubernetes-engine/docs/how-to/latest/network-isolation). Direct IP access is disabled.
- Default [Autopilot](../infra/live/dev/cluster/) runs in `us-central1`. Check regional quota, [GKE charges](https://cloud.google.com/kubernetes-engine/pricing), address, NAT and logging costs. The PostgreSQL path adds a 10 GiB disk. Optional Standard uses two `e2-standard-2` workers and needs room for a third during upgrades.
- The GKE VPC uses `10.42.0.0/16`. Check for overlap. [GKE manages cluster firewall rules](https://docs.cloud.google.com/kubernetes-engine/docs/concepts/firewall-rules). The starter relies on the implied egress allow. Cloud NAT gives private nodes outbound internet access. Pod policies restrict ingress only. Review organizational firewall rules and egress requirements separately. The Cloud Run example has no VPC attachment.

</details>

## Local profile

Use one Linux checkout per environment. `source scripts/session.sh` selects a private directory outside Git for gcloud, ADC, kubeconfig and release files. Run `echo "$dev"` to see the path. A new clone or move can change the path. Separate directories prevent accidental reuse on one workstation. Use separate OS identities or machines for clients that require isolation.

If you already have a project and this profile has no credentials, run `source scripts/session.sh && env -u GOOGLE_APPLICATION_CREDENTIALS gcloud auth login --no-launch-browser --update-adc` with the intended account. Older checkouts used `~/.local/share/kdp/dev`. Keep that directory private and intact until verified recovery. Never copy credentials from an unrelated project.

## Resume and update

<details>
<summary>Same checkout · Verify the existing project and six state addresses</summary>

In the original checkout, skip new project setup. [Session setup](../scripts/session.sh) selects the private gcloud profile and kubeconfig, restricts new file permissions and sets the Terraform directory shortcuts. [Preflight](../scripts/dev.py) checks tracked source, ignored inputs and CLI/ADC identity.

```bash
source scripts/session.sh &&
  test -f "$boot/backend.gcs.tf" &&
  test -s "$boot/.terraform/terraform.tfstate" &&
  python3 -m scripts.dev preflight &&
  test "$(terraform -chdir="$boot" workspace show)" = default &&
  terraform -chdir="$boot" output &&
  terraform -chdir="$boot" state list
```

Require successful commands and verify the original project, bucket and six state addresses (project, three APIs, budget and bucket). Stop if anything is missing. If bootstrap still outputs `gke`, follow the [upgrade notes](../infra/live/dev/cluster/README.md#upgrade-from-bootstrap-settings) first. Expect no resource changes. Continue to [choose a target](#choose-a-target).

</details>

<details>
<summary>Existing project in a fresh checkout</summary>

Use the original reviewed deployment commit. Restore the ignored `infra/bootstrap/dev/terraform.tfvars` and [sign in to this checkout’s profile](#local-profile). Obtain the original bucket name independently. Verify bucket ownership and that the exact state object exists before initializing.

```bash
source scripts/session.sh &&
  test ! -e "$boot/backend.gcs.tf" &&
  test ! -e "$boot/.terraform" &&
  test ! -e "$boot/terraform.tfstate" &&
  test ! -e "$boot/terraform.tfstate.backup" &&
  python3 -m scripts.dev preflight &&
  read -r -p 'Existing state bucket name: ' bucket &&
  [[ $bucket =~ ^tfstate-dev-[a-f0-9]{24}$ ]] &&
  gcloud storage buckets describe "gs://$bucket" &&
  gcloud storage objects describe "gs://$bucket/dev/bootstrap/default.tfstate" --format='value(name)'
```

Only after those checks, connect this empty checkout to the existing backend. Reject any migration prompt. If setup was interrupted or local state exists, preserve all copies and reconcile the inventory before retrying.

```bash
python3 -m scripts.dev preflight &&
  test ! -e "$boot/backend.gcs.tf" &&
  cp "$boot/backend.tf.example" "$boot/backend.gcs.tf" &&
  terraform -chdir="$boot" init -input=false -lockfile=readonly -backend-config="bucket=${bucket:?}"
```

Repeat the resume check and verify a clean bootstrap plan. Compare each state inventory with live resources before proceeding. Verify each existing layer’s GCS state object before reconnecting.

- **GKE** — Restore any cluster overrides in `infra/live/dev/cluster/terraform.tfvars`. From the original commit, restore the verified `release.json` and `argo-install/` under `$dev`, or rerun the [original release preparation](#choose-a-target) with the same workload, repository and digest. Compare the lock and both live Application sources. Preserve the original database identity for an active database. Run `python3 -m scripts.dev init foundation` and `python3 -m scripts.dev init cluster`, then [reconnect platform](#4-apply-the-kubernetes-baseline). Check the provider target carefully. Never reinstall Argo CD or rebootstrap a running database.
- **Cloud Run** — Restore original overrides in `infra/live/dev/cloud-run/terraform.tfvars`. Run `python3 -m scripts.dev init cloud-run`, confirm the project, service, region, revision names and traffic, and resume from the last applied phase. Never replay an old saved plan.

</details>

## New project

Terraform creates the bucket for you. The [GCS backend](https://developer.hashicorp.com/terraform/language/backend/gcs) requires an existing bucket, so the first apply saves its state locally. [Migrate it once](https://docs.cloud.google.com/docs/terraform/resource-management/store-state). All later layers start directly in GCS.

<details>
<summary>1 · Sign in, review six creates and apply bootstrap</summary>

Install Terraform 1.11–1.x, Python 3.10+, Git and Google Cloud CLI. Start in a fresh checkout. If inputs already exist, stop and check whether this is an existing project. Confirm the `*.tfvars` ignore rule before editing.

```bash
source scripts/session.sh &&
  test ! -e "$boot/terraform.tfvars" &&
  cp "$boot/terraform.tfvars.example" "$boot/terraform.tfvars" &&
  git check-ignore -v "$boot/terraform.tfvars"
```

Sign in to the dedicated profile and create Application Default Credentials (ADC). Keep account details private.

```bash
if [[ ! -e "${GOOGLE_APPLICATION_CREDENTIALS:?}" ]]; then
  env -u GOOGLE_APPLICATION_CREDENTIALS gcloud auth login --no-launch-browser --update-adc
fi && python3 -m scripts.dev preflight && gcloud billing accounts list --filter='open=true'
```

Edit only `infra/bootstrap/dev/terraform.tfvars`. Replace both sample IDs, match billing currency and choose a monthly alert. The [project ID](https://docs.cloud.google.com/resource-manager/docs/creating-managing-projects) must be globally unique. Budget alerts do not cap charges.

```bash
python3 -m scripts.dev preflight &&
  terraform -chdir="$boot" init -input=false -lockfile=readonly &&
  terraform -chdir="$boot" validate &&
  test "$(terraform -chdir="$boot" workspace show)" = default &&
  terraform -chdir="$boot" plan -input=false -out=bootstrap.tfplan
```

Expect only the project, three API registrations, state bucket and budget. Verify the project, billing link and budget before applying. Re-plan after a delay or change.

```bash
python3 -m scripts.dev preflight && terraform -chdir="$boot" apply bootstrap.tfplan
```

</details>

<details>
<summary>2 · Move state to the new bucket and verify it</summary>

Confirm billing, budget recipients, [default service account grants](https://docs.cloud.google.com/compute/docs/access/service-accounts#default_service_account) and bucket ownership. Record the six addresses. Stop if the bucket contains objects.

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

Back up `infra/bootstrap/dev/terraform.tfstate` privately outside Git. The copy activates the [backend](../infra/bootstrap/dev/backend.tf.example). Terraform asks whether to copy the state. Confirm only for the verified empty bucket.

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

Require the same six addresses and **No changes** (exit 0). Preserve the private backup. For [ADC quota errors](https://docs.cloud.google.com/docs/authentication/troubleshoot-adc) use only an authorized project with `serviceusage.services.use`.

</details>

## Choose a target

- **[Cloud Run](cloud-run.md)** — Follow the independent service runbook. Skip all GKE steps.
- **GKE** — Use Bash, Git, GNU Make, Python 3.10+, PyYAML, OpenSSL, Terraform 1.11–1.x, Helm 4, Google Cloud CLI, the [GKE auth plugin](https://docs.cloud.google.com/kubernetes-engine/docs/how-to/cluster-access-for-kubectl) and kubectl 1.36. Check `gke-gcloud-auth-plugin --version`.

For GKE, choose **one** release on a reviewed, published commit before creating compute. Keep HEAD fixed except during a [reviewed version change](delivery.md#deploy-another-version).

| Workload | Prepare once | Verified before provisioning |
| --- | --- | --- |
| [HTTP starter](delivery.md#http-service) | `make release-ready` | Helm values, ingress overlay, Argo CD chart and CRDs. Verify custom registry pulls separately. |
| [Go API and PostgreSQL](delivery.md#go-url-shortener) | `make release-ready WORKLOAD=url-shortener` | The same checks plus the GHCR manifest, migration and database inputs. |

The release lock binds the checkout to the selected workload. [Using a fork or changing release](delivery.md#release-inputs) requires a fresh review.

## 3. GKE foundation and cluster

Complete foundation before the cluster. **The cluster apply starts compute and network charges.** Set a teardown time.

Each `python3 -m scripts.dev init` checks the identity and backend, runs Terraform initialization and passes upstream outputs through ignored `upstream.auto.tfvars.json`. Each layer has a separate plan and approval.

<details>
<summary>Foundation · Enable APIs and create the worker identity</summary>

Expect eight API registrations including Cloud DNS, one worker identity and a `roles/container.defaultNodeServiceAccount` grant.

```bash
python3 -m scripts.dev init foundation &&
  terraform -chdir="$foundation" plan -input=false -out=foundation.tfplan
```

After review, apply and allow IAM to propagate.

```bash
python3 -m scripts.dev preflight foundation && terraform -chdir="$foundation" apply foundation.tfplan
```

</details>

<details>
<summary>Cluster · Provision the network and private workers</summary>

Confirm [mode and location](../infra/live/dev/cluster/README.md#choose-gke-placement) before planning. Keep both fixed through teardown.

```bash
python3 -m scripts.dev init cluster &&
  terraform -chdir="$cluster" plan -input=false -out=cluster.tfplan
```

For a new Autopilot deployment expect five creates (VPC, subnet, router, NAT and regional cluster). Check `enable_autopilot = true`, the dedicated identity, private nodes and DNS endpoint. Standard adds a sixth resource for the worker pool. Stop on unexpected changes or replacements. The disposable cluster disables deletion protection.

```bash
python3 -m scripts.dev preflight cluster --plan cluster.tfplan && terraform -chdir="$cluster" apply cluster.tfplan
```

</details>

## 4. Apply the Kubernetes baseline

<details>
<summary>Connect to GKE and apply namespace policies</summary>

Use the actual location output, whether a region or a zone. Verify the DNS endpoint and context. An empty Autopilot cluster can have no workload nodes yet. Standard should show its configured pool.

```bash
python3 -m scripts.dev preflight cluster &&
  project=$(terraform -chdir="$boot" output -raw project_id) &&
  location=$(terraform -chdir="$cluster" output -raw location) &&
  gcloud container clusters get-credentials kdp-dev --dns-endpoint --project "${project:?}" --location "${location:?}" &&
  python3 -m scripts.dev init platform &&
  kubectl --kubeconfig="$dev/kubeconfig" --context="gke_${project}_${location}_kdp-dev" get nodes &&
  terraform -chdir="$platform" plan -input=false -out=platform.tfplan
```

Check `enable_database_namespace` against the release. Expect **3 managed resources** for `app-dev`, or **6 total** with `data-dev`. Terraform creates restricted namespaces, adopts each default service account and creates a tokenless runtime account per namespace. The operator installs [default-deny ingress, quotas and inspection permissions](../deploy/platform/namespaces/) with `make argo-install` before starting a workload. Leave the namespaces empty until then.

This layout targets a fresh installation. If an existing plan would remove namespaces, quotas, roles or policies, stop. Keep the original revision for teardown or arrange a reviewed ownership transfer.

```bash
python3 -m scripts.dev preflight platform --plan platform.tfplan &&
  terraform -chdir="$platform" apply platform.tfplan
```

</details>

**Next** · [Install Argo CD and deploy](delivery.md#install-argo-cd). Return here to retire compute.

## Retire dev compute

[Retire the workload](delivery.md#retire-the-workload) first. Namespace deletion can destroy data. Inspect volumes and external services because [disks can outlive GKE](https://docs.cloud.google.com/kubernetes-engine/docs/how-to/deleting-a-cluster). Keep the cluster reachable until platform state is empty.

<details>
<summary>Review and retire the Kubernetes baseline, then the cluster</summary>

```bash
python3 -m scripts.dev preflight platform &&
  terraform -chdir="$platform" plan -destroy -input=false -out=retire.tfplan
```

Expect only the selected namespaces and their baseline. Recheck the target and workload inventory before applying.

```bash
python3 -m scripts.dev preflight platform --plan retire.tfplan &&
  terraform -chdir="$platform" apply retire.tfplan && terraform -chdir="$platform" state list
```

Verify empty platform state. If platform setup never began, confirm the missing prefix in GCS and check live inventory first.

```bash
python3 -m scripts.dev preflight cluster &&
  terraform -chdir="$cluster" plan -destroy -input=false -out=retire.tfplan
```

Review the cluster, workers and networking before applying.

```bash
python3 -m scripts.dev preflight cluster --plan retire.tfplan &&
  terraform -chdir="$cluster" apply retire.tfplan && terraform -chdir="$cluster" state list
```

Verify empty state. Check GKE, VMs, disks, addresses, forwarding rules, NAT and billing. The project, budget, foundation and bucket remain. [Retire Cloud Run separately](cloud-run.md#retire-cloud-run). Back up state outside the project before removing protections.

</details>

<details>
<summary>Rebuild a retired cluster</summary>

Do not replace a live cluster to change modes. Retire workloads, verify empty remote platform state, retire the old cluster and verify empty cluster state. Take exclusive access. Only then change mode or location and provision the replacement. Preserve the project, bucket, old location and original kubeconfig path.

If the workload or commit changes, archive the retired release in the same private profile **after verifying both live inventory and state are empty**. Confirm that the old database and disk are gone and follow the [database identity cleanup](delivery.md#retire-the-workload) if applicable. Keep the gcloud profile, kubeconfig and Terraform inputs intact.

```bash
source scripts/session.sh &&
  retired=$(mktemp -d "$dev/retired.XXXXXXXX") &&
  mv "$dev/release.json" "$argo" "$retired/"
```

Switch to the reviewed published commit and [prepare the replacement release](#choose-a-target) before creating compute. For the identical commit and workload, keep the verified files and recheck with `python3 scripts/release.py --check`.

Fetch new credentials as in step 4, stopping before `init platform`. If the endpoint or database namespace selection changed after retirement, use `python3 -m scripts.dev refresh-platform`. To switch locations or migrate an old `zone` field, explicitly confirm the previous location, for example `python3 -m scripts.dev refresh-platform --previous-location us-central1-a`. This verifies the new GKE target, unchanged project and kubeconfig path, and existing empty remote platform state before updating local inputs. It refuses missing, unreadable or nonempty state.

Run `python3 -m scripts.dev init platform` and review a fresh platform plan. Do not reuse saved plans from the old cluster.

</details>
