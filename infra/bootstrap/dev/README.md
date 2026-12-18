# Dev project and Terraform state

Start with the [Google Cloud guide](../../../docs/google-cloud.md) from the
repository root. Bootstrap creates the project, budget and GCS state bucket
shared by the GKE and Cloud Run paths. Edit only the ignored
`infra/bootstrap/dev/terraform.tfvars` for your deployment.

| File | What to trace |
| --- | --- |
| [terraform.tfvars.example](terraform.tfvars.example) | Example values copied into a private `terraform.tfvars`. Replace both sample IDs. |
| [variables.tf](variables.tf) | Types, defaults and validation for naming and budget inputs. |
| [project.tf](project.tf) | Project module, billing association, labels and the Storage, IAM and Billing Budgets APIs. |
| [providers.tf](providers.tf) | Default user credentials and a dedicated quota project for the Budget API. |
| [budget.tf](budget.tf) | Project number filter and 50%, 90%, 100% actual-spend notifications. |
| [state_bucket.tf](state_bucket.tf) | Private, versioned state bucket with deletion protection. |
| [backend.tf.example](backend.tf.example) | GCS state prefix activated after bootstrap. |
| [outputs.tf](outputs.tf) | Project ID and state bucket for later roots. |

The project ID is permanent. The display name can be changed independently.
Both the project ID and the derived bucket name must be globally available.
Input validation checks syntax and rejects the examples. Only the cloud
APIs can confirm availability and permissions.

The project and bucket have provider deletion protection and Terraform
`prevent_destroy`. The bucket uses uniform access and public access prevention.
Lifecycle cleanup applies to archived generations after 30 days and five
newer generations. A bucket-wide retention lock could prevent Terraform
from releasing its state lock.

For a new project, `make dev-bootstrap` saves a private backup, activates the
ignored `backend.gcs.tf` and asks Terraform to migrate the initial local state.
See the [one-time setup](../../../docs/google-cloud.md#new-project). For an existing project,
reconnect to the correct bucket **before** planning.

[Cluster settings](../../live/dev/cluster/README.md#choose-gke-placement) live
in the GKE root. If upgrading an existing installation, follow its
[upgrade notes](../../live/dev/cluster/README.md#upgrade-from-bootstrap-settings)
before planning.

[Google Cloud project rules](https://docs.cloud.google.com/resource-manager/docs/creating-managing-projects) ·
[GCS backend](https://developer.hashicorp.com/terraform/language/backend/gcs) ·
[Budget API](https://docs.cloud.google.com/billing/docs/how-to/budget-api)
