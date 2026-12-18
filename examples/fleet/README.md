# Deliver one service to registered clusters

The dev installer registers one root Application on one cluster. Its ApplicationSet controller stays scaled to zero. This optional example uses a **separate central Argo CD installation**. It ships no registrations or credentials. Choose one controller for each workload.

| Pattern | Who selects targets? | Result |
| --- | --- | --- |
| [ApplicationSet](applicationset.yaml) | An administrator labels registered clusters | The controller generates one HTTP Application per match. |
| [App of Apps](app-of-apps/root.yaml.in) | An administrator reviews a directory of [child Applications](app-of-apps/children/) | Syncing the parent creates the named children. |

## Prepare the targets

1. Register remote clusters with unique DNS-safe names such as `dev-a`. Keep credentials in the central installation. Use annotation-based [resource tracking](https://argo-cd.readthedocs.io/en/stable/user-guide/resource_tracking/) so the release name `http-service` stays consistent across targets.
2. Provision the restricted `app-dev` [namespace baseline](../../deploy/kubernetes-baseline/namespaces/app-dev/), `runtime` service account and [HTTP ingress exception](../../deploy/kubernetes-baseline/network-policies/overlays/http-service/) on each target. Keep network policy under separate ownership. Scope remote credentials to this namespace and the required resource kinds. Start with an unoccupied target.
3. In your private configuration, replace the example URLs in [project.yaml](project.yaml) with exact registered API servers. Remove unused destinations. Install this AppProject centrally. It allows only Deployments, Services and HPAs in `app-dev`.

## Choose a pattern

**ApplicationSet** · Enable the ApplicationSet controller centrally. Review and install [the generator](applicationset.yaml). Add both `kdp.example/environment=dev` and `kdp.example/http-service=enabled` to one [cluster registration](https://argo-cd.readthedocs.io/en/stable/operator-manual/applicationset/Generators-Cluster/). Set these labels on the registration Secret. Verify `http-dev-a` is Synced and Healthy and check the remote pods before enrolling the next cluster.

**App of Apps** · Treat this as [administrator access](https://argo-cd.readthedocs.io/en/stable/operator-manual/cluster-bootstrapping/). In an administrator-only repository, set the [child](app-of-apps/children/http-dev-a.yaml) destination to the approved server. Preserve its directory path and publish the reviewed commit. Replace both repository placeholders and the commit placeholder in [root.yaml.in](app-of-apps/root.yaml.in) with that repository URL and full commit SHA. Apply the resulting AppProject and parent Application centrally. Inspect the parent diff, including each child's project, then manually sync `fleet-root`. The child syncs automatically.

## Change or retire

Both routes use the same [pinned platform revision](https://github.com/WarriorIcon/kubernetes-delivery-platform/commit/e18af70e134f28bcdf5c7ae864e6ba050ff3674c) and digest-pinned HTTP sample. Promote or revert by changing the workload commit in the owning manifest. For App of Apps, also advance the parent's admin commit and review its sync.

Before removal, stop generation or parent reconciliation. Verify ownership and finalizers, then remove the child without cascading. [Resource preservation](https://argo-cd.readthedocs.io/en/stable/operator-manual/applicationset/Application-Deletion/) can leave pods serving and incurring charges. Remove the verified remote workload and its dedicated ingress exception before unregistering the cluster. The single-cluster teardown does not manage fleet resources.

Run `python3 -m unittest discover -s tests -p test_fleet.py` from the repository root for offline manifest checks. Live fleet operation has not been verified.
