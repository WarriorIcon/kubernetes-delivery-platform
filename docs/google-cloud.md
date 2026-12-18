# Run the platform on Google Cloud

Use a dedicated dev project and **one operator at a time**. Run Make from the repository root in Bash. Your first deployment creates a project. Later builds reuse its private state bucket, APIs and IAM.

| Starting point | Next step |
| --- | --- |
| Explore without spending | [Preview locally](../README.md#quick-start) or run `make preview-bootstrap` for a provider-mocked Terraform plan. |
| First deployment | [Bootstrap once](#new-project), then [choose a target](#choose-a-target). |
| Same project, same checkout | [Check the existing environment](#resume-and-update). Skip bootstrap. |
| Finished or stopping early | [Remove dev compute](#retire-dev-compute). |

## Before you start

Use a private Linux or WSL checkout of a reviewed, published GitHub commit. Install Bash, GNU Make, Git, Python 3.10+ with PyYAML, Terraform 1.11–1.x and the Google Cloud CLI. GKE also requires Helm 4, kubectl 1.36 and the [GKE auth plugin](https://docs.cloud.google.com/kubernetes-engine/docs/how-to/cluster-access-for-kubectl). Install OpenSSL for the PostgreSQL example.

- Confirm access to create projects, link billing, set budgets and manage service APIs, IAM and storage. For GKE, check regional quota, network permissions, `iam.serviceAccounts.actAs` on the node identity and `container.clusters.connect` for DNS access.
- Review [GKE pricing](https://cloud.google.com/kubernetes-engine/pricing) and choose a stop time. Workload resources, storage, Cloud NAT, IP addresses and logging can incur charges. **Budgets alert you. They do not cap spending.**
- Keep plans, inputs, logs and credentials private. [Session setup](../scripts/session.sh) selects a checkout-specific gcloud profile, ADC and kubeconfig outside Git. To locate it, run `source scripts/session.sh && echo "$dev"`.

## New project

Copy the template once. Edit the ignored copy only after Git confirms the ignore rule.

```bash
umask 077
boot=infra/bootstrap/dev
test ! -e "$boot/terraform.tfvars" &&
  cp "$boot/terraform.tfvars.example" "$boot/terraform.tfvars" &&
  git check-ignore -v "$boot/terraform.tfvars"
```

In `infra/bootstrap/dev/terraform.tfvars`, replace both sample IDs. Choose a [globally unique project ID](https://docs.cloud.google.com/resource-manager/docs/creating-managing-projects), the billing account's currency and a monthly alert threshold. Keep GKE placement in the [cluster root](../infra/live/dev/cluster/README.md#choose-gke-placement).

```bash
make dev-bootstrap
```

[Bootstrap](../scripts/bootstrap.sh) opens the dedicated sign-in flow if necessary. Review exactly six creates — the project, three API registrations, a budget and a versioned bucket. Approve the saved plan only for the intended billing account. Terraform needs the bucket before it can use the [GCS backend](https://developer.hashicorp.com/terraform/language/backend/gcs).

The command backs up the initial state privately, checks the new bucket and asks Terraform to [copy state into GCS](https://docs.cloud.google.com/docs/terraform/resource-management/store-state). Confirm migration only to the verified empty bucket. Expect six state addresses and a final **No changes** plan. Check budget recipients and [default account grants](https://docs.cloud.google.com/compute/docs/access/service-accounts#default_service_account).

## Choose a target

**GKE** · Choose one command. The default regional Autopilot cluster uses private nodes in `us-central1`. Check the dedicated `10.42.0.0/16` address space for overlap. [Standard mode](../infra/live/dev/cluster/README.md#choose-gke-placement) is available for explicit node pool control.

| Workload | Command |
| --- | --- |
| Hello World · stateless HTTP service | `make dev-up` |
| Both examples on one cluster | `make dev-up WORKLOAD=url-shortener EXTRA_APPS=hello-world` |
| Go API with disposable PostgreSQL and a 10 GiB disk | `make dev-up WORKLOAD=url-shortener` |
| Go API with [image tracking](promotion.md) | `make dev-up WORKLOAD=url-shortener TRACK_DEV=true` |
| [Your own service](delivery.md#bring-your-own-service) from a published fork | `make dev-up WORKLOAD=orders GITOPS_REPO=https://github.com/OWNER/REPO.git` |

The first service is the primary. Additional services share the same trust boundary and start on their own digest. Run `make tree` and `make preview` with the same options before provisioning. With tracking enabled, only the primary image follows `main`. Otherwise the installation commit pins both `values.yaml` and `image.yaml`.

**Cloud Run** · [Deploy an authenticated service and split traffic across revisions](cloud-run.md). This path skips the GKE foundation, cluster and Argo CD.

### What dev-up does

The [workflow](../scripts/dev.sh) checks the selected commit before provisioning. Read each plan before approving it. Stop on any unexpected target, deletion or replacement. Allow several minutes for GKE and Argo CD to become ready.

| Stage | What changes | Expected on a fresh build |
| --- | --- | --- |
| [Release](../scripts/release.py) | Check aggregate rollout capacity, published Git inputs and pinned GHCR images. Prepare the parent in the private profile. | No cluster changes. |
| [Foundation](../infra/live/dev/foundation/) | Enable APIs, create a node service account and grant its role. | 10 creates. Retained on subsequent builds. |
| [Cluster](../infra/live/dev/cluster/gke.tf) | Create a VPC, subnet, router, NAT and GKE. | 5 creates for Autopilot, 6 for Standard. |
| [Namespace controls](../kubernetes-baseline/namespaces/) | Connect via the verified DNS endpoint and apply Kustomize manifests. | Restricted accounts, quotas and default-deny ingress. |
| [Argo CD](../scripts/install-argo.sh) | Install the pinned Helm chart and register `kdp-root`. | Network children sync first. |
| [Workload](delivery.md#deploy-a) | Check policy, initialize PostgreSQL if selected and enable each service. | Migration requires separate approval. At least two available API replicas. |

Continue with `make dev-status` and [inspect the Argo CD tree](delivery.md#watch-in-the-dashboard).

<details>
<summary>Inspect individual Terraform plans</summary>

Run `make dev-plan LAYER=foundation` followed by `make dev-apply LAYER=foundation` after review. For the cluster, use `make dev-plan` and `make dev-apply`. The default layer is `cluster`. Each apply displays the saved plan, asks for confirmation and verifies the target. These commands operate on one root only. Use the full workflow for a fresh environment.

The [guard](../scripts/dev.py) selects the bucket from bootstrap and verifies the backend, workspace, identity and saved variables. Each [backend](../infra/live/dev/cluster/backend.tf) selects its own state prefix. Ignored `upstream.auto.tfvars.json` files pass only the required outputs from earlier roots. Terraform owns Google Cloud resources. [Kubernetes controls](../kubernetes-baseline/) and [application settings](../applications/) live outside Terraform.

</details>

## Retire dev compute

Use the same checkout and published revision. Keep the release lock, login and cluster credentials in place. Stop port-forwards with Ctrl+C. If you ran the optional test client, use the original terminal with its [exported client IDs](delivery.md#go-url-shortener). Remove any optional recommendation-only VPA first.

```bash
make dev-down
```

**This permanently deletes the disposable database and disk.** The project ID prompt confirms the target for workload deletion. The project itself stays in place.

1. Verify the project, live cluster endpoint and namespace identities. Stop if an unrelated workload is present. Inspect the full namespace inventory before removing any workload. The command removes the recorded test client if present.
2. Confirm workload retirement. [Retirement](../scripts/retire.py) detaches the parent before its children, removes the workloads and policy exceptions, then releases the PostgreSQL claim and disk.
3. Verify storage is gone and remove the owned namespaces. Unexpected objects stop cleanup for inspection.
4. Review the Terraform destroy plan. Before applying, the guard checks each deletion against the allowed Terraform address, prior resource ID, project and location. Expect the cluster and four network resources, plus the worker pool for Standard. Approve only that inventory.

Require empty cluster state. Run `make dev-status` to inspect remaining cloud resources. [Disks can outlive GKE](https://docs.cloud.google.com/kubernetes-engine/docs/how-to/deleting-a-cluster). Check for unexpected disks, addresses, forwarding rules and routers, then review billing after reporting catches up. The project, budget, foundation and GCS state remain. [Cloud Run cleanup](cloud-run.md#retire-cloud-run) is independent.

## Resume and update

After successful retirement, the workflow archives the previous release privately. Use `make dev-up` again from a reviewed, published revision. If a cluster is active, inspect `make dev-status` and [the current release](delivery.md#inspect-an-existing-deployment) before changing anything.

### Reconnect after an interruption

If Terraform finished creating GKE but you stopped before fetching credentials, use the original published commit and the same `WORKLOAD`, `EXTRA_APPS`, `TRACK_DEV` and `GITOPS_REPO` options as `dev-up`. A second authorized operator can use a fresh clone with the original ignored Terraform inputs and their **own** Google login.

```bash
make dev-recover
make dev-status
```

Enter the existing project ID. [Recovery](../scripts/recover.sh) finds its protected bucket, reconnects the three Terraform roots and compares the live GKE endpoint with state. It applies no plans or Kubernetes objects. Recovery checks ownership without pulling historical images or downloading Argo CD. Existing namespaces require matching receipts. On a bare cluster, the selection is provisional. Correct the options and retry without deleting local files. The recovery record permits inspection and cleanup only.

For a bare cluster, run `make release-ready` with the original options to verify sources and images before [Argo CD installation](delivery.md#install-argo-cd). For a partial deployment, inspect the resources before resuming or use `make dev-down` to retire them.

Each [namespace](../scripts/namespaces.sh) creation records its UID, Git revision, selected services and release fingerprint under `dev/receipts/<kube-system-uid>/` in the state bucket. Recovery checks the live owner, UID and inventory before recreating local records. If a receipt upload failed, keep the original checkout and inspect its local UID record. Never infer ownership from a matching name. Recovery cannot restore database keys or test-client IDs.

<details>
<summary>Recover an interrupted operation</summary>

- **Sign-in expired** · Run `source scripts/session.sh && env -u GOOGLE_APPLICATION_CREDENTIALS gcloud auth login --no-launch-browser --update-adc` with the original account. Verify that both credential types belong to that account.
- **Cancelled at the first project approval** · Only if apply never started, review the saved plan with `source scripts/session.sh && terraform -chdir="$boot" show bootstrap.tfplan`. Confirm no project was created and no state or backend exists. Preserve the cancelled plan privately with `archive=$(mktemp -d "$dev/cancelled.XXXXXXXX") && mv -- "$boot/bootstrap.tfplan" "$archive/"`. Retry `make dev-bootstrap` for a fresh plan. If apply might have started, follow the interrupted bootstrap procedure.
- **Bootstrap interrupted** · Preserve all local and remote state. Use `source scripts/session.sh` and `terraform -chdir="$boot" state list` after verifying the active backend. Compare with live inventory. If the bucket exists, inspect its versioned objects before any migration. Never overwrite remote state or reuse a partially applied plan.
- **Foundation failed** · Inspect its state and run a fresh `make dev-plan LAYER=foundation`. Review the remaining actions before applying. A transient API registration failure can leave earlier resources in state.
- **Cluster created, Argo CD incomplete** · Verify the endpoint and [inspect install progress](delivery.md#install-argo-cd). Resume only missing stages. Never adopt existing namespaces, rerun a migration blindly or force a release lock.
- **Teardown stopped** · Read the first failed check. Resolve remaining resources or missing permissions before retrying. If only the cluster remains, confirm the Applications, namespaces and persistent volumes are absent. Preserve every state object until verified recovery.
- **GKE already deleted** · If a destroy stopped after cluster removal, retry `make dev-down` with the original checkout and release lock. It requires complete, empty cluster and disk inventories before skipping Kubernetes. The only permitted deletes are the dev subnet, NAT, router and VPC in the checked project. Review the fresh plan. Empty cluster state and an absent VPC allow release archival. Stop on partial inventory or unexpected resources.
- **Earlier version managed namespaces with Terraform** · Finish cleanup on the original revision. The new version checks that `dev/platform` state is absent or empty and refuses to adopt legacy namespaces.

</details>
