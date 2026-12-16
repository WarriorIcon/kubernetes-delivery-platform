# Dev project and Terraform state

This is the shared entry point for five Terraform roots. It creates six managed resources
for a new standalone Google Cloud project. Start with the
[operator guide](../../../docs/google-cloud.md) and `make prepare-dev` from
the repository root. Keep the directory layout intact so the
[project module](../../modules/project/) resolves correctly.

| File | What to trace |
| --- | --- |
| [terraform.tfvars.example](terraform.tfvars.example) | Example values copied into a private `terraform.tfvars`. Replace both sample IDs. |
| [variables.tf](variables.tf) | Types, defaults and validation for naming, budget and GKE inputs. |
| [main.tf](main.tf) | Project module, billing association, labels and the Storage, IAM and Billing Budgets APIs. |
| [providers.tf](providers.tf) | Default user credentials and a dedicated quota project for the Budget API. |
| [budget.tf](budget.tf) | Project number filter and 50%, 90%, 100% actual-spend notifications. |
| [storage.tf](storage.tf) | Private, versioned state bucket with deletion protection. |
| [backend.tf](backend.tf) | GCS state prefix activated after bootstrap. |
| [outputs.tf](outputs.tf) | Project ID, state bucket and GKE placement for later roots. |

The project ID is permanent. The display name can be changed independently.
Both the project ID and the derived bucket name must be globally available.
Input validation checks syntax and rejects the examples. Only the cloud
APIs can confirm availability and permissions.

The project and bucket have provider deletion protection and Terraform
`prevent_destroy`. The bucket uses uniform access and public access prevention.
Lifecycle cleanup applies to archived generations after 30 days and five
newer generations. A bucket-wide retention lock could prevent Terraform
from releasing its state lock.

The private working copy initially keeps the backend declaration in
`backend.tf.pending`. Create the bucket with local state, then follow the
[one-time migration](../../../docs/google-cloud.md#2-migrate-bootstrap-state).
Existing installations must reconnect to their known state before planning.

## Choose GKE placement

Set `gke` in the private `terraform.tfvars` before the first bootstrap plan.
Omitting the object selects two `e2-standard-2` workers in `us-central1-a`.
To change only the zone, replace the example's entire `gke` block with
`gke = { zone = "us-central1-b" }`. Check availability and quota for the
chosen worker size and one surge worker.

Bootstrap records these settings without creating compute. The
[cluster root](../../live/dev/cluster/) receives the zone, machine type and
worker count through the private handoff. Its network region follows the
zone. The state bucket and Cloud Run locations are configured separately.
Keep the same inputs through teardown. If the handoff changes, stop and
review the existing cluster state before proceeding. A zone change can
replace the cluster.

[Google Cloud project rules](https://docs.cloud.google.com/resource-manager/docs/creating-managing-projects) ·
[GCS backend](https://developer.hashicorp.com/terraform/language/backend/gcs) ·
[Budget API](https://docs.cloud.google.com/billing/docs/how-to/budget-api)
