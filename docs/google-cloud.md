# Operate the dev environment

Use a dedicated standalone project and a trusted Linux or WSL Bash session.
The public workflow uses mock providers and has no Google credentials.
Real plans read Google Cloud APIs and applies can incur charges.

1. For the shortener, [verify the release](delivery.md) before provisioning.
2. Complete bootstrap and GCS migration once per project (steps 1 and 2).
3. Choose GKE (steps 3 and 4), [Cloud Run](cloud-run.md), or both.
   Their state and teardown are independent.

You run `terraform plan`, review the saved plan with `terraform show`, then
decide whether to apply it. [dev.py](../scripts/dev.py) checks the account
and target, initializes backends and passes outputs between roots.
It cannot approve, apply or destroy infrastructure.

## Scope and cost

- **GKE compute.** The defaults are a zonal GKE Standard cluster in `us-central1-a`, two
  `e2-standard-2` workers with 30 GiB balanced disks, and Cloud NAT.
  Allow for one surge worker. Check regional quota for six vCPUs and
  90 GiB of worker disks with surge, plus the 10 GiB database disk.
  Verify external IP and project quotas too. Check [GKE pricing](https://cloud.google.com/kubernetes-engine/pricing),
  compute, storage, NAT, IP, logging and traffic costs. Set a stop time.
  Budget alerts do not stop spend.
  For shared-core `e2-medium` workers the dev root requires three nodes
  to meet Google's [network policy sizing guidance](https://docs.cloud.google.com/kubernetes-engine/docs/how-to/network-policy).
- **GKE networking.** A dedicated VPC partitions `10.42.0.0/16` into node, pod, Service and
  control-plane ranges. Check overlap before connecting other networks.
  Workers use private addresses and Private Google Access. NAT permits
  general outbound traffic. The workload policies restrict ingress only.
- **GKE control plane.** The DNS endpoint is reachable via Google APIs and requires IAM
  authorization. Direct IP access is disabled. The default REGULAR version
  in the zone must support [creating a cluster without a temporary pool](https://docs.cloud.google.com/kubernetes-engine/docs/how-to/creating-a-zonal-cluster)
  (1.36.4-gke.1469000 or newer). The plan checks this.
- **Permissions.** This procedure assumes the account can create a project without an
  organization, link the selected billing account and manage budgets,
  APIs, IAM and storage. Check `billing.resourceAssociations.create`,
  `billing.budgets.create` and `billing.budgets.get` on the account. Verify
  project quota, Service Usage and the billing currency. An existing
  authorized quota project may be required for initial API calls. Confirm
  the permissions for the chosen path. GKE requires networking, cluster
  and namespace permissions, `iam.serviceAccounts.actAs` on the node identity and
  `container.clusters.connect` for [DNS access](https://docs.cloud.google.com/kubernetes-engine/docs/how-to/latest/network-isolation).
  Organization policies may require a different parent or permissions.

## 1. Prepare and review bootstrap

Inspect `git status -sb` and review the commit at `HEAD`. Run from the
repository root with Git and the [local prerequisites](../README.md#quick-start).
Install the Google Cloud CLI. For GKE, check the
[GKE auth plugin](https://docs.cloud.google.com/kubernetes-engine/docs/how-to/cluster-access-for-kubectl)
before creating any resources. Use a fresh shell without Terraform, Google
or Kubernetes overrides. Both commands must succeed for GKE.

```bash
gcloud version && gke-gcloud-auth-plugin --version
```

Stop on any error. Preparation exports committed deployment files and
refuses modified, staged or stray Terraform inputs. It records the revision
in `SOURCE_COMMIT` and never refreshes an existing installation.

```bash
# Skip this block if release preparation already exported this commit.
make validate && make validate-terraform && make prepare-dev
```

For new and returning sessions, start from the approved checkout.
Keep the private copy on the Linux filesystem outside Git and shared
drives. For an existing project, [resume with its state](#resume-and-update).

```bash
umask 077
platform_repo=$(pwd -P)
dev="$HOME/.local/share/kdp/dev"
run="$dev/infra"
boot="$run/bootstrap/dev"
export CLOUDSDK_CONFIG="$dev/gcloud"
export KUBECONFIG="$dev/kubeconfig"
revision=$(git rev-parse --verify 'HEAD^{commit}') &&
  test "$revision" = "$(cat "$run/SOURCE_COMMIT")" &&
  mkdir -p "$CLOUDSDK_CONFIG" &&
  cd "$boot" && pwd
```

Open the private `terraform.tfvars` in your editor. The two ID placeholders in
the supplied template deliberately fail validation. Edit this file only in your
private copy. The optional `gke` object lets you change placement before
bootstrap, for example `gke = { zone = "us-central1-b" }`. Omitted fields
use the defaults. State storage stays in `US-CENTRAL1` and the independent
Cloud Run service stays in `us-central1`.

| Input | Example | Decision |
| --- | --- | --- |
| `project_id` | `example-k8s-delivery-dev` | Use your own short team or project prefix. Verify global availability. |
| `project_name` | `Kubernetes Delivery - Dev` | Choose a recognizable, editable console name. |
| `billing_account_id` | `000000-000000-000000` | Use the raw ID of an authorized account. |
| `budget_currency` | `USD` | Match the actual billing account currency. |
| `monthly_budget` | `10` | Choose a positive whole amount in that currency. |
| `gke.zone` | `us-central1-a` | Check the release, capacity and regional network costs. |
| `gke.machine_type` | `e2-standard-2` | Also supports `e2-standard-4` and `e2-medium`. |
| `gke.node_count` | `2` | Choose 1–3 workers. Use 3 with `e2-medium`. |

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
state or plan output into a PR. Keep the installed operator code and private
profile trusted. Run the checks from a private terminal only.

```bash
if [[ "$CLOUDSDK_CONFIG" == "$HOME/.local/share/kdp/dev/gcloud" && ! -e "$CLOUDSDK_CONFIG/application_default_credentials.json" ]]; then
  gcloud auth login --no-launch-browser --update-adc
fi
export GOOGLE_APPLICATION_CREDENTIALS="${CLOUDSDK_CONFIG:?}/application_default_credentials.json"
python3 "$run/dev.py" preflight &&
  gcloud billing accounts list --filter='open=true'
```

The preflight works before state exists. It checks the dedicated paths,
rejects credential, endpoint, encryption and debug overrides, and compares
the Google user behind both credentials via [UserInfo](https://developers.google.com/identity/openid-connect/openid-connect#obtainuserinfo).
It displays the verified account locally. Confirm this is the account you
intend to use and that you can link the selected billing account and manage
its budgets. Matching identities alone do not establish those permissions.

On a [quota project error](https://docs.cloud.google.com/docs/authentication/troubleshoot-adc),
identify the affected API first. Only use an existing, authorized project
where you have `serviceusage.services.use`. In the dedicated profile, run
`gcloud auth application-default set-quota-project "$quota_project"` with
that verified ID, then repeat preflight. Stop if there is no suitable project.

Use the default workspace and local backend for the first plan. Keep the
preflight checks alongside Terraform commands. Keep logs, diagnostics and
[saved plans](https://developer.hashicorp.com/terraform/cli/commands/plan)
private. Even with the billing input masked,
[budget resource IDs](https://registry.terraform.io/providers/hashicorp/google/8.12.0/docs/resources/billing_budget#attributes-reference)
include the account ID.

```bash
python3 "$run/dev.py" preflight &&
  terraform -chdir="${boot:?}" init -input=false -lockfile=readonly &&
  terraform -chdir="$boot" validate &&
  test "$(terraform -chdir="$boot" workspace show)" = default &&
  terraform -chdir="${boot:?}" plan -input=false -out=bootstrap.tfplan &&
  terraform -chdir="$boot" show bootstrap.tfplan
```

Expect six creates, no changes and no deletes. Inspect the project, Storage,
IAM and Billing Budgets API registrations, the bucket and the monthly
budget. The provider enables Compute to remove the
default VPC. Check the target and the labels on resources that support them.
Applying a saved plan executes immediately. Re-plan after changes or a delay.

```bash
python3 "$run/dev.py" preflight && terraform -chdir="${boot:?}" apply bootstrap.tfplan
```

If a step fails, inspect `terraform state list` and the original project
before retrying. Preserve partial state and resolve permissions. Import an
existing resource only after verifying ownership and the intended address.
Never retry with a second project to bypass a partial apply. Confirm the
budget recipients, standalone project parent and [default Compute service
account grants](https://docs.cloud.google.com/compute/docs/access/service-accounts#default_service_account).
Investigate inherited or unexpected Editor access before creating workers.

## 2. Migrate bootstrap state

Only on the first successful bootstrap, check the destination and compare
state addresses. A fresh bucket can report no matching objects. Stop if
there is existing state, an ownership mismatch or an access error.

```bash
cd "${boot:?}" && python3 "$run/dev.py" preflight &&
  project=$(terraform output -raw project_id) &&
  bucket=$(terraform output -raw state_bucket) &&
  gcloud config set project "${project:?}"
gcloud projects describe "$project" --format='yaml(projectId,projectNumber,parent)'
gcloud projects get-iam-policy "$project" --flatten='bindings[].members' \
  --filter='bindings.members:compute@developer.gserviceaccount.com' --format='table(bindings.role,bindings.members)'
gcloud billing projects describe "$project"
gcloud storage buckets describe "gs://${bucket:?}"
gcloud storage ls "gs://$bucket/"
terraform state list
```

Review `backend.tf.pending`. Enable it in this same private directory,
then confirm the prompt to copy local state to the intended bucket.
Keep the same working directory and Terraform data throughout migration.

```bash
cd "${boot:?}" && python3 "$run/dev.py" preflight &&
  test ! -e backend.tf && cp -n backend.tf.pending backend.tf &&
  terraform init -migrate-state -lockfile=readonly -backend-config="bucket=${bucket:?}"
gcloud storage objects describe "gs://$bucket/dev/bootstrap/default.tfstate" --format='value(name)'
terraform state list
python3 "$run/dev.py" preflight && terraform plan -input=false -detailed-exitcode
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

`dev.py init` checks the account, upstream GCS backend and default workspace.
It runs `terraform init` for the chosen root and writes only the required
outputs into that root's private `upstream.auto.tfvars.json`. Billing inputs
stay in bootstrap. If inputs differ, inspect the existing state before
changing them. Use the same shell for the following commands.

```bash
python3 "${run:?}/dev.py" init foundation &&
  terraform -chdir="$run/live/dev/foundation" plan -input=false -out=foundation.tfplan &&
  terraform -chdir="$run/live/dev/foundation" show foundation.tfplan
```

Check seven API registrations, the dedicated node service account and
one additive `roles/container.defaultNodeServiceAccount` grant. Confirm the
operator can act as that identity. After approval, apply the reviewed plan.

```bash
python3 "${run:?}/dev.py" preflight foundation &&
  terraform -chdir="$run/live/dev/foundation" apply foundation.tfplan
```

**Cost checkpoint.** Allow time for IAM propagation. Verify the [release](delivery.md)
and stop time before creating workers. Expect a VPC, subnet, router, NAT
gateway, cluster and worker pool.

```bash
python3 "${run:?}/dev.py" init cluster &&
  terraform -chdir="$run/live/dev/cluster" plan -input=false -out=cluster.tfplan &&
  terraform -chdir="$run/live/dev/cluster" show cluster.tfplan
```

Check the zone, worker count, disks, identity, endpoint access, surge and
deletion protection. The reusable module protects clusters by default.
The disposable dev root explicitly opts out. If the zone's default release
is too old, stop and review placement. Changing zones after initialization
requires reviewing the private bootstrap `gke` input, its applied output
and the existing cluster state. A zone change can replace a running cluster.
Keep the original settings through teardown.

```bash
python3 "${run:?}/dev.py" preflight cluster --plan cluster.tfplan &&
  terraform -chdir="$run/live/dev/cluster" apply cluster.tfplan
```

## 4. Apply the Kubernetes baseline

Use only the dedicated kubeconfig generated by gcloud. The helper resolves
the **named** context and compares its server with a fresh [GKE DNS
endpoint](https://docs.cloud.google.com/kubernetes-engine/docs/reference/rest/v1/projects.locations.clusters#DNSEndpointConfig)
for the explicit project, zone and cluster. It rejects alternate TLS and
proxy settings. Terraform pins that URL alongside the file and context.
These checks assume a trusted credential plugin and private workstation.

```bash
python3 "$run/dev.py" preflight cluster &&
  project=$(terraform -chdir="$boot" output -raw project_id) &&
  zone=$(terraform -chdir="$run/live/dev/cluster" output -raw location) &&
  KUBECONFIG="$dev/kubeconfig" gcloud container clusters get-credentials kdp-dev \
    --dns-endpoint --project "${project:?}" --zone "${zone:?}"
```

Verify the named target while initializing. Expect two Ready workers with
the defaults. Use explicit context and file arguments even when a different
context is current.

```bash
python3 "$run/dev.py" init platform &&
  context="gke_${project:?}_${zone:?}_kdp-dev" &&
  kubectl --kubeconfig="$dev/kubeconfig" --context="$context" get nodes &&
  terraform -chdir="$run/live/dev/platform" plan -input=false -out=platform.tfplan &&
  terraform -chdir="$run/live/dev/platform" show platform.tfplan
```

Review 15 managed objects including two existing default service accounts
adopted in the new namespaces. Confirm ownership. Immediately before applying,
recheck the live endpoint against the file, generated settings and saved
plan. Stop if any differ. The helper reads the plan in memory only.

```bash
python3 "$run/dev.py" preflight platform --plan platform.tfplan &&
  terraform -chdir="$run/live/dev/platform" apply platform.tfplan &&
  python3 "$run/dev.py" preflight platform &&
  for ns in lab-dev lab-dev-db; do
    kubectl --kubeconfig="$dev/kubeconfig" --context="${context:?}" -n "$ns" get quota,role,serviceaccount,networkpolicy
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

**Continue with the workload.** Use the same Bash session to follow the
[delivery runbook](delivery.md). Select A, observe a rollout and restore A.
Then return here for cleanup.

## Retire dev compute

Keep the dedicated profile and kubeconfig active. Verify the project, context,
claims, reclaim policies, disks and external services. Namespace deletion
can destroy data. [GKE retains persistent disks during cluster deletion](https://docs.cloud.google.com/kubernetes-engine/docs/how-to/deleting-a-cluster).

If you deployed workloads, follow [Retire the workload](delivery.md#retire-the-workload)
first. The interactive `python3 "$run/scripts/retire.py"` command removes
the application and database, including the disposable data. Confirm the
disk is gone. No separate Argo CD uninstall is needed on this dedicated cluster.

### Platform

Review a destroy plan while the Kubernetes API is still reachable.
Expect only the two workload namespaces and their baseline objects.

```bash
python3 "${run:?}/dev.py" preflight platform &&
  terraform -chdir="$run/live/dev/platform" plan -destroy -input=false -out=retire.tfplan &&
  terraform -chdir="$run/live/dev/platform" show retire.tfplan
```

After approval, recheck the saved target and workload inventory. Preflight
stops on remaining Applications, controllers, claims or associated volumes.
Each saved plan applies immediately.

```bash
python3 "${run:?}/dev.py" preflight platform --plan retire.tfplan &&
  terraform -chdir="$run/live/dev/platform" apply retire.tfplan &&
  terraform -chdir="$run/live/dev/platform" state list
```

### Cluster

Proceed only after confirming empty platform state and no remaining workload
resources. If you stopped before creating the platform, verify this against
the live inventory and any existing remote state. A missing output alone
does not prove a resource is gone. Resolve partial failures before continuing.

```bash
python3 "${run:?}/dev.py" preflight cluster &&
  terraform -chdir="$run/live/dev/cluster" plan -destroy -input=false -out=retire.tfplan &&
  terraform -chdir="$run/live/dev/cluster" show retire.tfplan
```

Check the cluster, workers, VPC, subnet, router and NAT. Preflight checks
the saved cluster inputs and requires empty platform state. If platform
setup never started, it checks that the platform prefix is absent from
the verified bucket. Resolve missing state or access errors before retrying.
After approval, apply the cluster plan and verify empty state.

```bash
python3 "${run:?}/dev.py" preflight cluster --plan retire.tfplan &&
  terraform -chdir="$run/live/dev/cluster" apply retire.tfplan &&
  terraform -chdir="$run/live/dev/cluster" state list
```

Check GKE, Compute Engine, disks, addresses, forwarding rules and NAT in the
intended project. Recheck billing after usage reporting catches up. Foundation,
project, budget and state storage remain. [Retire Cloud Run separately](cloud-run.md#retire-cloud-run).
Permanent project closure requires a state backup outside the project and
deliberate removal of deletion protections.

## Rebuild a retired cluster

After both teardowns, keep the private inputs and existing GCS prefixes.
Recreate the cluster with the same project and zone and fetch its new
credentials as in step 4. The replacement can have a different DNS endpoint.
Normal initialization refuses to silently replace a previous target.

If **only the endpoint changed**, confirm the earlier teardown succeeded,
the old platform state is empty and no other operator is using it. After
fetching credentials, run this once before repeating `init platform`.

```bash
python3 "${run:?}/dev.py" refresh-platform
```

The helper verifies the backend and workspace, the named context and live
GKE server, and requires an existing, readable state object with no resources.
It updates the endpoint in the private platform inputs only. It never
applies a plan or changes remote state. Create a fresh plan in step 4.
If state is missing, nonempty or unreadable, stop and reconcile the state
and inventory first. If no platform handoff exists, use normal initialization.

## Resume and update

For an existing installation, resume the same private copy with the shell
setup and ADC export from step 1. Never repeat bootstrap from empty local
state. For upgrades compare `SOURCE_COMMIT` to the reviewed revision.
Check all modules, root configuration, locked providers and helper scripts.
Preserve live backend settings, inputs, state and credentials. Older copies
lack the new GKE output and provider input. Upgrade bootstrap first and
review the output change, then reconcile each affected handoff with the
existing state. Reinitialize after module or provider changes. Record the new
revision only after verifying the deployed files and reviewing fresh plans.

`make prepare-dev` refuses to replace a private copy. For recovery on a
fresh workstation use the known bucket and existing project inputs, activate
`backend.tf` before the first init and initialize directly with
`python3 "$run/dev.py" preflight && terraform init -lockfile=readonly -backend-config="bucket=$bucket"`.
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
make pre-push
```

This local target scans all locally reachable Git revisions and commit
messages. It requires a full clone and Gitleaks. It does not install hooks.
Keep the output private. Scanners can miss personal details and account IDs.
The hosted workflow scans pull requests and pushes to `main`. A feature
branch can become public before that workflow runs.
