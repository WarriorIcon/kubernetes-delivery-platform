# Google Cloud project

Create one standalone project, link billing and enable the APIs the caller selects.
The [dev bootstrap](../../bootstrap/dev/project.tf) also provisions a state bucket and
a budget outside this module.

## Usage

```hcl
module "project" {
  source = "../../modules/project"

  project_id      = var.project_id
  project_name    = var.project_name
  billing_account = var.billing_account_id
  labels          = local.labels
  services        = ["storage.googleapis.com"]
}
```

## Inputs

| Name | Type | Purpose |
| --- | --- | --- |
| `project_id` | string | Required, globally unique, permanent identifier. Keep personal data out of this value. |
| `project_name` | string | Required, editable display name. |
| `billing_account` | string | Required billing account ID. Supply this sensitive input privately. |
| `labels` | map of strings | Project labels. Defaults to an empty map. |
| `services` | set of strings | API service names. Defaults to an empty set. |

## Outputs and lifecycle

Both `project_id` and the Google-assigned project `number` depend on completion of
the requested API registrations. Use these outputs for resources that need those APIs.

The module leaves network creation to the caller. It guards the project against
replacement and deletion. Removing an entry from `services` leaves the API enabled.
Keep plans and state private because they can contain the billing account ID.
