# Deliver Hello World to registered clusters

This optional example uses a **separate central Argo CD installation**. The dev installer manages a single cluster. It supplies no fleet registrations or credentials.

| Choose one pattern | Who selects targets? | What Argo CD creates |
| --- | --- | --- |
| [ApplicationSet](applicationset.yaml.in) | An administrator labels registered clusters | One Application per matching cluster |
| [App of Apps](app-of-apps/root.yaml.in) | An administrator reviews each [child Application](app-of-apps/children/hello-world-dev-a.yaml.in) | The named children when the parent syncs |

## Prepare each target

1. Register a cluster with a DNS-safe name such as `dev-a`. Keep credentials in the central installation. Use annotation-based [resource tracking](https://argo-cd.readthedocs.io/en/stable/user-guide/resource_tracking/) so the Helm release name `hello-world` stays consistent across targets.
2. Provision the [app-dev namespace baseline](../../kubernetes-baseline/namespaces/app-dev/), `runtime` service account and [Hello World ingress exception](../../kubernetes-baseline/network-policies/overlays/hello-world/). Scope the remote credentials to the namespace and required resource kinds. Start with an unoccupied target.
3. In a private copy of [project.yaml](project.yaml), replace the example URLs with exact registered API servers. Remove unused destinations. Install the AppProject centrally. It permits only Deployments, Services and HPAs in `app-dev`.

## Pin the sources

The `.yaml.in` files are templates. In your private copies, replace `REVIEWED_PLATFORM_COMMIT` with the full published Git SHA containing the [chart](../../helm/charts/http-application/), [Hello World settings](../../applications/hello-world/dev/values.yaml) and [image digest](../../applications/hello-world/dev/image.yaml). Save the completed manifests without the `.in` suffix.

**ApplicationSet** · Enable the central ApplicationSet controller. Review and install the [generator](applicationset.yaml.in). Add `kdp.example/environment=dev` and `kdp.example/hello-world=enabled` to one [cluster registration Secret](https://argo-cd.readthedocs.io/en/stable/operator-manual/applicationset/Generators-Cluster/). Verify `hello-world-dev-a` is Synced and Healthy and check the pods before enrolling another cluster.

**App of Apps** · Treat this as [administrator access](https://argo-cd.readthedocs.io/en/stable/operator-manual/cluster-bootstrapping/). Set the [child](app-of-apps/children/hello-world-dev-a.yaml.in) destination to the approved server. Publish it in the same directory in an administrator-only repository. In the [parent](app-of-apps/root.yaml.in), replace `REVIEWED_ADMIN_REPOSITORY` and `REVIEWED_ADMIN_COMMIT` with that repository URL and full Git SHA. Apply the AppProject and parent centrally. Review the diff including each child's project, then manually sync `fleet-root`. The child syncs automatically.

## Change or retire

Promote or revert by changing the platform SHA in the selected template's completed manifest. For App of Apps, also advance the parent's admin commit and review its sync.

Before removal, stop generation or parent reconciliation. Verify ownership and finalizers, then remove the child without cascading. [Resource preservation](https://argo-cd.readthedocs.io/en/stable/operator-manual/applicationset/Application-Deletion/) can leave pods serving and incurring charges. Remove the verified workload and its dedicated ingress exception before unregistering the cluster. The single-cluster teardown does not manage fleet resources.
