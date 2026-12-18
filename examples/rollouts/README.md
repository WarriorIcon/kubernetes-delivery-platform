# Choose a rollout strategy

The dev installer uses a Kubernetes Deployment. The canary and blue-green examples are **local previews** for [Argo Rollouts](https://argo-rollouts.readthedocs.io/). Argo CD syncs configuration. The Rollouts controller manages traffic changes and approval pauses.

| Strategy | Where to look | What happens on the next release |
| --- | --- | --- |
| Rolling update · dev default | [Deployment strategy](../../helm/charts/http-application/templates/deployment.yaml) | Start one extra pod. Wait for replacement capacity before retiring an old pod. |
| Canary · preview | [Canary steps](canary/kustomization.yaml) | Target 50% of replicas on the new version, then pause for approval. Request percentages can differ from replica counts. |
| Blue-green · preview | [Service switch](blue-green/kustomization.yaml) and [preview Service](blue-green/preview-service.yaml) | Test the new revision through `hello-world-preview`. On approval, switch `hello-world` to it. Budget for both versions. |

The [base](base/kustomization.yaml) renders the [shared HTTP chart](../../helm/charts/http-application/) with a [standalone preview image](base/values.yaml), replaces the Deployment with a Rollout and retargets its HPA. Each overlay supplies one strategy. A live rollout requires the Argo Rollouts controller and CRDs, a dedicated `rollout-demo` namespace, a `runtime` service account, network policies and a metrics API for autoscaling. The dev installer and teardown do not manage that namespace.

<details>
<summary>Render the examples locally</summary>

Use Helm 4 and kubectl with Kustomize 5.8.1 or newer. From the repository root, inspect `spec.strategy` in each result.

```bash
kubectl kustomize --enable-helm examples/rollouts/canary
kubectl kustomize --enable-helm examples/rollouts/blue-green
```

</details>
