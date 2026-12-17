# Workload namespace

Create one namespace with restricted Pod Security, resource quotas, service
accounts and an ingress policy. The [dev platform root](../../live/dev/platform/main.tf)
adds a second instance only when the workload needs a database.

## Usage

```hcl
module "baseline" {
  source = "../../../modules/kube-baseline"

  namespace = "example"
  quota = {
    pods        = 6
    cpu         = "1"
    memory      = "1Gi"
    storage_gib = 0
  }
}
```

## Inputs and output

Supply a dedicated `namespace` DNS label outside `default` and the `kube-` prefix.
The required `quota` object sets namespace-wide ceilings.

| Field | Meaning |
| --- | --- |
| `pods` | Positive whole number of Pods. Include room for rolling updates. |
| `cpu`, `memory` | Total resource requests in Kubernetes quantities. Set both requests in workload manifests. |
| `storage_gib` | Zero blocks persistent volume claims. A positive whole number allows one claim up to that many GiB. |

Use the `service_account` output as the Pod's `serviceAccountName`. The module disables
automatic API token mounting on both the runtime and default service accounts.
It defines a read-only `workload-observer` Role and leaves bindings to the caller.

## Network scope

Configure the Kubernetes provider for a cluster that enforces NetworkPolicy.
The baseline denies ingress by default and leaves egress unrestricted.
The [platform network project](../../../deploy/argocd/network-project.yaml) reconciles
[only the selected workload’s ingress rules](../../../deploy/platform/network-policies/).
Quotas block NodePort and LoadBalancer Services.
