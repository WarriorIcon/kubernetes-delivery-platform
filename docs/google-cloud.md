# Operate the dev environment

Use one dedicated, standalone project and a trusted Linux or WSL shell.
A live plan reads Google Cloud APIs. An apply can incur charges. The public
validation workflow uses mock providers and has no Google credentials.
Complete steps 1 and 2 once. Then choose GKE (steps 3 and 4) or
[Cloud Run](cloud-run.md). Neither path requires the other.

## Scope and cost

- **GKE only.** The defaults are a zonal GKE Standard cluster in `us-central1-a`, two
  `e2-standard-2` workers with 30 GiB balanced disks, and Cloud NAT.
  Reserve capacity for one surge worker. Check [GKE pricing](https://cloud.google.com/kubernetes-engine/pricing),
  compute, storage, NAT, IP, logging and traffic costs. Set a stop time.
  Budget alerts do not stop spend.
  For shared-core `e2-medium` workers the dev root requires three nodes
  to meet Google's [network policy sizing guidance](https://docs.cloud.google.com/kubernetes-engine/docs/how-to/network-policy).
- **GKE only.** A dedicated VPC partitions `10.42.0.0/16` into node, pod, Service and
  control-plane ranges. Check overlap before connecting other networks.
  Workers use private addresses and Private Google Access. NAT permits
  general outbound traffic. The workload policies restrict ingress only.
- **GKE only.** The DNS control plane is reachable via Google APIs and requires IAM
  authorization. Direct IP access is disabled. The default REGULAR version
  in the zone must support [creating a cluster without a temporary pool](https://docs.cloud.google.com/kubernetes-engine/docs/how-to/creating-a-zonal-cluster)
  (1.36.4-gke.1469000 or newer). The plan checks this.
- This procedure assumes the account can create a project without an
  organization, link the selected billing account and manage budgets,
  APIs, IAM and storage. Verify
  project quota, Service Usage and the billing currency. An existing
  authorized quota project may be required for initial API calls. Confirm
  the permissions for the chosen path. GKE requires networking, cluster
  and namespace permissions, `iam.serviceAccounts.actAs` on the node identity and
  `container.clusters.connect` for [DNS access](https://docs.cloud.google.com/kubernetes-engine/docs/how-to/latest/network-isolation).
  Organization policies may require a different parent or permissions.

## 1. Prepare and review bootstrap

Review the source, then run these commands from the repository root. Use
a fresh shell without Terraform, Google or Kubernetes overrides. Stop on any
error. A prepared copy is a snapshot. Review changes before updating it.

```bash
make validate-terraform && make prepare-dev
```

The following shell setup is also the starting point for later sessions.
Keep this directory on the Linux filesystem outside Git and shared drives.

```bash
umask 077
dev="$HOME/.local/share/kdp/dev"
run="$dev/infra"
boot="$run/bootstrap/dev"
export CLOUDSDK_CONFIG="$dev/gcloud"
export KUBECONFIG="$dev/kubeconfig"
mkdir -p "$CLOUDSDK_CONFIG"
cd "$boot" && pwd
```

Open the private `terraform.tfvars` in your editor. The two ID placeholders in
the supplied template deliberately fail validation. Edit this file only in your
private copy. No changes to Terraform source are needed for the defaults.

| Input | Example | Decision |
| --- | --- | --- |
| `project_id` | `example-k8s-delivery-dev` | Use your own short team or project prefix. Verify global availability. |
| `project_name` | `Kubernetes Delivery - Dev` | Choose a recognizable, editable console name. |
| `billing_account_id` | `000000-000000-000000` | Use the raw ID of an authorized account. |
| `budget_currency` | `USD` | Match the actual billing account currency. |
| `monthly_budget` | `10` | Choose a positive whole amount in that currency. |

[Project IDs](https://docs.cloud.google.com/resource-manager/docs/creating-managing-projects)
use 6–30 lowercase letters, digits and hyphens. Start with a letter and end
with a letter or digit. IDs cannot be reused even after project deletion.
Names use 4–30 characters. Avoid personal details in either field. The
[bucket name is globally visible](https://docs.cloud.google.com/storage/docs/buckets#naming).
The prefix `tfstate-dev-` is followed by a truncated hash of the assigned
project number. This keeps raw identifiers out of the name. IAM controls access.

Sign in personally in this isolated configuration. The login command writes
application default credentials (ADC). Skip login when resuming a valid
session. Never paste authorization codes, credentials, private identifiers,
state or plan output into a PR.

```bash
if [[ "$CLOUDSDK_CONFIG" == "$HOME/.local/share/kdp/dev/gcloud" && ! -e "$CLOUDSDK_CONFIG/application_default_credentials.json" ]]; then
  gcloud auth login --no-launch-browser --update-adc
fi
export GOOGLE_APPLICATION_CREDENTIALS="${CLOUDSDK_CONFIG:?}/application_default_credentials.json"
test -s "$GOOGLE_APPLICATION_CREDENTIALS" && gcloud auth list
gcloud billing accounts list --filter='open=true'
```

Check the identity and billing association privately. Terraform masks
the billing input, but [budget resource IDs](https://registry.terraform.io/providers/hashicorp/google/8.12.0/docs/resources/billing_budget#attributes-reference)
include the account ID. Keep logs, diagnostics and [saved plans](https://developer.hashicorp.com/terraform/cli/commands/plan)
private. Review the first plan in the private
bootstrap directory, using the default workspace and local backend.

```bash
terraform init -input=false -lockfile=readonly
terraform validate
terraform plan -input=false -out=bootstrap.tfplan && terraform show bootstrap.tfplan
```

Expect six creates, no changes and no deletes. Inspect the project, Storage,
IAM and Billing Budgets API registrations, the bucket and the monthly
budget. The provider enables Compute to remove the
default VPC. Check the target and the labels on resources that support them.
Applying a saved plan executes immediately. Re-plan after changes or a delay.

```bash
terraform apply bootstrap.tfplan
```

If a step fails, inspect `terraform state list` and the original project
before retrying. Preserve partial state and resolve permissions. Import an
existing resource only after verifying ownership and the intended address.
Never retry with a second project to bypass a partial apply. Check default
service account grants and budget recipients once the project exists.

## 2. Migrate bootstrap state

Only on the first successful bootstrap, check the destination and compare
state addresses. A fresh bucket can report no matching objects. Stop if
there is existing state, an ownership mismatch or an access error.

```bash
project=$(terraform output -raw project_id)
bucket=$(terraform output -raw state_bucket)
gcloud config set project "${project:?}"
gcloud billing projects describe "$project"
gcloud storage buckets describe "gs://${bucket:?}"
gcloud storage ls "gs://$bucket/"
terraform state list
```

Review `backend.tf.pending`. Enable it in this same private directory,
then confirm the prompt to copy local state to the intended bucket.
Keep the same working directory and Terraform data throughout migration.

```bash
cp -n backend.tf.pending backend.tf
terraform init -migrate-state -lockfile=readonly -backend-config="bucket=${bucket:?}"
gcloud storage objects describe "gs://$bucket/dev/bootstrap/default.tfstate" --format='value(name)'
terraform state list
terraform plan -input=false -detailed-exitcode
echo "$?"
```

Confirm the six addresses match and the final exit code is 0. A 1 signals
an error and 2 means pending changes. Keep backups protected until verified.
Retire obsolete local plans and state copies after verification. Each live
root initializes directly against its own prefix in this bucket. Prefixes
separate state files. Use IAM and separate buckets for separate trust boundaries.

**Choose a target.** For an authenticated service and weighted traffic without
workers or NAT, continue with [Cloud Run](cloud-run.md). The remaining steps
here are specific to GKE.

## 3. GKE foundation and cluster

The private helper requires the dedicated CLI configuration and ADC paths
from step 1. Verify the active identity before working with live state.
These path checks cannot establish which account owns a credential.

The private `dev.py init` helper checks the upstream GCS backend and default
workspace, reads selected outputs, initializes the next backend and writes
an `upstream.auto.tfvars.json` in that root. It passes the project ID, node
identity or Kubernetes connection settings as needed. Billing inputs stay
in bootstrap. Terraform still runs in plain directories. Keep the active
shell setup from step 1 and review each plan before the separate apply.

```bash
python3 "$run/dev.py" init foundation &&
  cd "$run/live/dev/foundation" &&
  terraform plan -input=false -out=foundation.tfplan
```

Check seven API registrations, the dedicated node service account and
one additive `roles/container.defaultNodeServiceAccount` grant. Approve with
`terraform apply foundation.tfplan`. Confirm the operator can act as that
identity. Allow time for IAM propagation.

**Cost checkpoint.** Prepare your workload release and confirm the stop time
before creating workers. The cluster plan should create a VPC, subnet,
router, NAT gateway, cluster and worker pool.

```bash
python3 "$run/dev.py" init cluster &&
  cd "$run/live/dev/cluster" &&
  terraform plan -input=false -out=cluster.tfplan
```

Check the zone, worker count, disks, identity, endpoint access, surge and
deletion protection. The reusable module protects clusters by default.
The disposable dev root explicitly opts out. After review run
`terraform apply cluster.tfplan`. If the zone's default release is too old,
stop before provisioning. This quick start uses the default zone throughout.
To use another zone, review and persist a different cluster root default
before preparing the private copy. A later zone change can replace the cluster.

## 4. Apply the Kubernetes baseline

Use a dedicated kubeconfig. Check the actual project, location and context
before writing any Kubernetes resources.

```bash
project=$(terraform -chdir="$boot" output -raw project_id)
zone=$(terraform -chdir="$run/live/dev/cluster" output -raw location)
gcloud container clusters get-credentials kdp-dev --dns-endpoint \
  --project "${project:?}" --zone "${zone:?}"
kubectl config current-context
kubectl get nodes
```

Expect `gke_PROJECT_ZONE_kdp-dev` and two Ready workers with the defaults.
The provider selects that explicit context from the dedicated file.

```bash
python3 "$run/dev.py" init platform &&
  cd "$run/live/dev/platform" &&
  terraform plan -input=false -out=platform.tfplan
```

Review 15 managed objects including two existing default service accounts
adopted in the new namespaces. Run `terraform apply platform.tfplan` only
after confirming ownership, then inspect both namespaces.

```bash
for ns in lab-dev lab-dev-db; do
  kubectl -n "$ns" get quota,role,serviceaccount,networkpolicy
done
```

The namespaces enforce restricted Pod Security. Use the `runtime` account
and set CPU and memory requests on all containers. The app has no storage
claims. The database can request one claim of up to 10 GiB. Observer roles
are unbound. These quotas limit requests and Service types, not total cost.

Default-deny ingress is followed by these explicit TCP paths. Names below
are pod labels under `app.kubernetes.io/name`.

| From | To | Port |
| --- | --- | --- |
| lab-dev / probe | lab-dev / url-shortener | 8080 |
| lab-dev / url-shortener | lab-dev-db / postgres | 5432 |
| lab-dev-db / migrate | lab-dev-db / postgres | 5432 |

Reserve control of pod labels and secret mounts for trusted deployers.
Policies are additive and egress remains open. The baseline does not
install Argo CD, run a database or publish an application.

## Retire dev compute

Before deletion, retire any GitOps reconciliation and workloads, then review
claims, reclaim policies, disks and external services. Namespace deletion
can delete data. [GKE retains persistent disks during cluster deletion](https://docs.cloud.google.com/kubernetes-engine/docs/how-to/deleting-a-cluster).
Check the effective project, current context, default workspace, backend
and state inventory in both private roots. Keep the original authentication
and kubeconfig active. For a first teardown, inspect the platform plan.

```bash
terraform -chdir="${run:?}/live/dev/platform" plan -destroy -input=false -out=retire.tfplan
```

The plan should cover only the two namespaces and their baseline objects.
After review, run `terraform -chdir="$run/live/dev/platform" apply retire.tfplan`.
Confirm `terraform -chdir="$run/live/dev/platform" state list` is empty.
Then plan the cluster separately.

```bash
terraform -chdir="${run:?}/live/dev/cluster" plan -destroy -input=false -out=retire.tfplan
```

Check the cluster, workers, VPC, subnet, router and NAT. After approval, run
`terraform -chdir="$run/live/dev/cluster" apply retire.tfplan`. Check the
state and cloud inventory. Each saved plan applies immediately.

**Optional shortcut for a complete deployment.** Instead of the two saved
plans, `python3 "$run/dev.py" down-gke` checks both backends, the inputs and
context. It asks for the project ID, then runs interactive `terraform destroy`
for platform and cluster in that order. Each root requires approval. The
helper stops on failure or cancellation. Both procedures retain foundation,
project, budget and state storage. [Cloud Run has its own teardown](cloud-run.md#retire-cloud-run).

If the platform was never created or its destruction finished before cluster
teardown was cancelled, inspect both states. Confirm the platform has no
remaining resources and the original dev cluster is the intended target.
Then review `terraform -chdir="$run/live/dev/cluster" destroy` interactively.
For partial failures, inspect the state of the affected root first. A
missing output alone is insufficient proof that the resource is gone.

Check GKE, Compute Engine, disks, addresses, forwarding rules and NAT in
the intended project. Recheck billing after usage has caught up. Permanent
project closure needs a separate decision, state backup outside the project
and deliberate removal of deletion protections.

## Resume and update

For an existing installation, resume the same private copy with the shell
setup and ADC export from step 1. Never repeat bootstrap from empty local
state. To update code, review and compare the source and locked providers,
then update only the reviewed configuration and modules in the private copy.
Preserve backend settings, inputs, state, lock context and credentials.
Reinitialize after module or provider changes and review a fresh plan.

`make prepare-dev` refuses to replace a private copy. For recovery on a
fresh workstation use the known bucket and existing project inputs, activate
`backend.tf` before the first init and initialize directly with
`terraform init -lockfile=readonly -backend-config="bucket=$bucket"`.
Verify the state inventory before any plan.

## Before publishing

Install [Gitleaks](https://github.com/gitleaks/gitleaks) for the local scan.
Once the changes are staged, check that the public template is in the
index and matches the file tested by `make validate`. Stop on any error.
Review the staged patch privately, including the two placeholder IDs.

```bash
git var GIT_AUTHOR_IDENT
git var GIT_COMMITTER_IDENT
sample=infra/bootstrap/dev/terraform.tfvars.example
git ls-files --error-unmatch -- "$sample" && git diff --quiet -- "$sample" && make validate
git diff --cached --name-status
git diff --cached --check
git diff --cached
gitleaks git --pre-commit --staged --redact
```

After committing, verify the intended base and review **every** outgoing
commit, including its message and author. For a branch based on a current
`origin/main`, use the following checks before the first push.

```bash
git log --format=fuller --stat origin/main..HEAD
gitleaks git --log-opts="origin/main..HEAD" --redact
```

Keep the output private. Scanners can miss personal details and account IDs.
The hosted workflow scans pull requests and pushes to `main`. A feature
branch can become public before that workflow runs.
