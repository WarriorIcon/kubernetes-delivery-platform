# Namespace and workload identity

The [platform root](../../live/dev/platform/main.tf) creates `app-dev` and, for a PostgreSQL release, `data-dev`.
Each module instance owns the namespace, restricted Pod Security labels, default service account settings and the `runtime` service account.
Both accounts disable automatic token mounting. The only input is a dedicated DNS label (`namespace`). The output `service_account` supplies the Pod identity.

The operator installs [Kustomize namespace controls](../../../deploy/platform/namespaces/) before Argo CD or any workload starts.
Those controls limit storage and exposure, deny ingress by default and define an unbound observer Role.
The [network Application](../../../deploy/argocd/network-application.yaml) manages only the selected ingress exceptions.
Use a fresh namespace. Destroying it also deletes its contents.
