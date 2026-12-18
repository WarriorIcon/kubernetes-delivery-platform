# Preview canary and blue-green updates

Run these commands locally from the repository root. For Helm 4, use kubectl with Kustomize 5.8.1 or newer. Check with `kubectl version --client`. The dev cluster keeps its standard rolling Deployment.

```bash
kubectl kustomize --enable-helm examples/rollouts/canary
kubectl kustomize --enable-helm examples/rollouts/blue-green
```

The [base](base/kustomization.yaml) renders the [HTTP chart](../../deploy/charts/http-service/), changes the Deployment to a Rollout and points the HPA at it. Look at `spec.strategy` to see what would happen on the **next** image change after the first healthy revision.

- [Canary](https://argo-rollouts.readthedocs.io/en/stable/features/canary/) targets half the replicas on the candidate and pauses for approval. With two replicas, one would serve each revision. Actual request shares can vary.
- [Blue-green](https://argo-rollouts.readthedocs.io/en/stable/features/bluegreen/) keeps `http-service` on the active revision. Test the candidate through `http-service-preview` before promoting it. Allow capacity for both versions.

These are rendering examples. A live deployment needs a separately installed Argo Rollouts controller and CRDs, an isolated `rollout-demo` namespace, a `runtime` service account, network policies and a metrics API for autoscaling. Choose one strategy per service. The dev installer and teardown do not manage this namespace.
