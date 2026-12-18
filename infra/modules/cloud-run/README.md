# Authenticated Cloud Run service

Deploy a stateless HTTP container with a dedicated runtime service account.
The [dev Cloud Run root](../../live/dev/cloud-run/cloud_run.tf) uses two versions of
Google's hello-app to demonstrate staged rollout and rollback independently of GKE.

## Usage

```hcl
module "service" {
  source = "../../../modules/cloud-run"

  project_id = var.project_id
  name       = "kdp-dev-hello"
  region     = "us-central1"
  account_id = "kdp-dev-run"
  image      = "us-docker.pkg.dev/google-samples/containers/gke/hello-app@sha256:649188051906c9df7f87fb2ef04a21acbdb009c0877fa67b3132b83230411f6e"
}
```

## Inputs

| Name | Purpose |
| --- | --- |
| `project_id`, `name`, `region` | Project with IAM and Cloud Run APIs enabled, service name and deployment region. |
| `account_id` | New runtime service account ID. The deployer needs permission to act as this account. |
| `image` | Image pinned by SHA-256 digest. The container must listen on `0.0.0.0:8080`. |
| `routes` | List of existing short revision names and whole percentages, e.g. `[{ revision = var.stable_revision, percent = 100 }]`. Shares must add up to 100. The default empty list follows the latest revision. |
| `deletion_protection` | Defaults to `true`. The disposable dev root explicitly sets `false`. |

## Outputs and revision traffic

1. Deploy the first `image` with no routes. Save `latest_ready_revision` as A.
2. Change the image and explicitly route 100% to A. Save `latest_created_revision`
   as B and check that B is ready before sending traffic.
3. Adjust only `routes` to split traffic or move it all to B. For rollback, send
   100% back to A and keep the B image in the template.

The `image` output describes the template. The `traffic` output shows the requested
split. [Traffic changes](https://cloud.google.com/run/docs/rollouts-rollbacks-traffic-migration)
take time to propagate. Confirm the actual split and revision identities before proceeding.

## Access and scaling

The service has an internet-reachable `uri` with the Invoker IAM check enabled.
The module grants no invocation permissions or runtime project roles. Check
inherited permissions in the target project. Use `name` and `region` with the
[authenticated local proxy](https://cloud.google.com/run/docs/authenticating/developers)
as a principal allowed to invoke the service.

Instances can scale to zero. The [service-level maximum](https://cloud.google.com/run/docs/configuring/max-instances)
of two is shared across revisions and may be exceeded briefly. Each instance
uses one vCPU and 256 MiB of memory.
