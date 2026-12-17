"""Retire the disposable workload before Terraform removes its namespaces."""

import json
import sys


if __package__:
    from . import release
    from .cluster_client import owned
else:
    import release
    from cluster_client import owned

APP, DB = "app-dev", "data-dev"
ARGO = "applications.argoproj.io"
VPA = "verticalpodautoscalers.autoscaling.k8s.io"
CLAIM = "data-postgres-0"
MANAGER = "kdp-bootstrap"
OWNER = "app.kubernetes.io/managed-by"
POLICY_APP = "network-policy"
DB_POLICIES = {(DB, "api-to-database"), (DB, "migrate-to-database")}


def managed_resources(name):
    return tuple((APP, kind + "/" + name, "argocd") for kind in ("hpa", "deployment", "service"))


DATABASE = (
    (DB, "job/migrate", MANAGER),
    (DB, "statefulset/postgres", MANAGER),
    (DB, "service/postgres", MANAGER),
)
SECRETS = (
    (APP, "secret/application-db", MANAGER),
    (DB, "secret/application-db", MANAGER),
    (DB, "secret/postgres-server", MANAGER),
)
INVENTORY = "horizontalpodautoscalers,deployments,replicasets,statefulsets,daemonsets,replicationcontrollers,cronjobs,jobs,pods,services,pvc"


def _applications(kube):
    # Before the initial Argo CD install its CRD does not exist.
    if not kube("get", "crd/" + ARGO, "--ignore-not-found", "-o", "name").strip():
        return []
    return json.loads(kube("-n", "argocd", "get", ARGO, "-o", "json"))["items"]


def _matches_source(source, name, workload, lock):
    # Only A and B from the reviewed commit are valid teardown targets.
    base = {"repoURL": lock["repo"], "targetRevision": lock["revision"]}
    if name == POLICY_APP:
        return source == {**base, "path": f"{release.OVERLAYS}/{workload}"}
    return any(source == {**base, "path": release.CHART, "helm": {"valueFiles": release.value_files(workload, phase)}}
               for phase in (("a", "b") if lock["candidate"] else ("a",)))


def _check_applications(kube, workload, lock):
    # Either Application may already be absent after a partial install or teardown.
    projects = {workload: "delivery", POLICY_APP: "platform-network"}
    names = set()
    for app in _applications(kube):
        meta, spec = app["metadata"], app["spec"]
        name = meta["name"]
        source = spec.get("source", {})
        destination = spec.get("destination", {})
        if (name not in projects or name in names or meta.get("namespace") != "argocd"
                or meta.get("finalizers") or meta.get("labels", {}).get(OWNER) != MANAGER
                or spec.get("project") != projects[name] or spec.get("sources")
                or destination != {"server": "https://kubernetes.default.svc", "namespace": APP}):
            raise SystemExit("Review Argo CD Application ownership, project, release and finalizers.")
        if not _matches_source(source, name, workload, lock):
            raise SystemExit("Review the Application source for the selected workload.")
        names.add(name)
    return names


def _policies(kube, lock=None):
    """Keep the operator baseline and refuse to remove unrecognized exceptions."""
    allowed = {(APP, "client-to-http")} if lock else set()
    if lock and lock["postgres"]:
        allowed.update(DB_POLICIES)
    found = []
    for namespace in (APP, DB):
        rows = json.loads(kube("-n", namespace, "get", "networkpolicies.networking.k8s.io", "-o", "json"))
        for obj in rows["items"]:
            meta = obj["metadata"]
            name = meta["name"]
            if name == "default-deny-ingress":
                continue
            tracking = f"{POLICY_APP}:networking.k8s.io/NetworkPolicy:{namespace}/{name}"
            if ((namespace, name) not in allowed
                    or meta.get("namespace") != namespace or meta.get("labels", {}).get(OWNER) != "argocd"
                    or meta.get("annotations", {}).get("argocd.argoproj.io/tracking-id") != tracking):
                raise SystemExit(f"Review remaining NetworkPolicy {namespace}/{name} and its tracking ID.")
            found.append((namespace, "networkpolicy/" + name))
    return found


def _check_inventory(kube, namespace, allow_claim=False):
    objects = json.loads(kube("-n", namespace, "get", INVENTORY, "-o", "json"))["items"]
    for obj in objects:
        kind, name = obj["kind"], obj["metadata"]["name"]
        if kind == "Pod" and obj.get("status", {}).get("phase") in ("Succeeded", "Failed"):
            continue
        if allow_claim and kind == "PersistentVolumeClaim" and name == CLAIM:
            continue
        raise SystemExit(f"Inspect the remaining {namespace}/{kind}/{name} before proceeding.")


def _volumes(kube):
    # A previous run may have deleted the claim but timed out waiting for its disk.
    volumes = json.loads(kube("get", "pv", "-o", "json"))["items"]
    return [v for v in volumes if v["spec"].get("claimRef", {}).get("namespace") in (APP, DB)]


def _check_vpa(kube):
    # The optional VPA is operator-managed and may not be installed on Standard.
    if kube("get", "crd/" + VPA, "--ignore-not-found", "-o", "name").strip():
        for namespace in (APP, DB):
            if kube("-n", namespace, "get", VPA, "-o", "name").strip():
                raise SystemExit("Review and remove the remaining VPA before retirement.")


def assert_retired(kube):
    """Block namespace destruction on residual workload resources, even after a partial run."""
    _check_vpa(kube)
    if _applications(kube):
        raise SystemExit("Retire the Argo CD Applications first.")
    _policies(kube)
    for namespace in (APP, DB):
        _check_inventory(kube, namespace)
    if _volumes(kube):
        raise SystemExit("A workload volume remains. Check the claim, disk and reclaim policy.")


def _delete(kube, namespace, resource, cascade="foreground"):
    print("Retiring", namespace, resource)
    kube("-n", namespace, "delete", resource, "--cascade=" + cascade, "--wait=true", "--timeout=3m")


def _storage(kube):
    text = kube("-n", DB, "get", "pvc/" + CLAIM, "--ignore-not-found", "-o", "json")
    claim = json.loads(text) if text.strip() else None
    volumes = _volumes(kube)
    if len(volumes) > 1:
        raise SystemExit("Unexpected workload volumes. Review storage before teardown.")
    volume = volumes[0] if volumes else None
    if volume:
        spec = volume["spec"]
        ref = spec["claimRef"]
        if (ref["namespace"] != DB or ref["name"] != CLAIM or spec["persistentVolumeReclaimPolicy"] != "Delete"):
            raise SystemExit("Expected the dev PostgreSQL volume with Delete reclaim policy.")
    if claim:
        meta = claim["metadata"]
        if (meta.get("labels", {}).get(OWNER) != MANAGER or meta["name"] != CLAIM or meta["namespace"] != DB):
            raise SystemExit("Unexpected PostgreSQL claim ownership.")
        # A Pending claim can be unbound if the worker never scheduled.
        if not volume and not claim["spec"].get("volumeName") and claim["status"]["phase"] == "Pending":
            return meta["uid"], None
        if (not volume or claim["spec"].get("volumeName") != volume["metadata"]["name"]
                or spec["claimRef"].get("uid") != meta["uid"]):
            raise SystemExit("The database claim and volume do not match.")
    return (claim["metadata"]["uid"] if claim else None, volume["metadata"]["name"] if volume else None)


def retire(kube, project, lock):
    """Stop reconciliation, wait for dependent pods, then retire the single-use claim."""
    if not sys.stdin.isatty() or not project:
        raise SystemExit("Workload retirement requires a project and an interactive terminal.")
    workload = lock["workload"]
    release.app_dir(workload)
    postgres = lock["postgres"]
    resources = managed_resources(workload) + (DATABASE if postgres else ())
    print("Retiring", workload, "in project", project)
    if postgres:
        print("Deleting data-postgres-0 permanently destroys the database and the underlying disk.")
    if input("Type the dev project ID to confirm permanent deletion: ") != project:
        raise SystemExit("Cancelled.")

    _check_vpa(kube)
    apps = _check_applications(kube, workload, lock)
    _policies(kube, lock)

    # Inspect all named targets before the first deletion. Check ownership again at each step.
    if postgres:
        storage = _storage(kube)
    else:
        _check_inventory(kube, DB)
    for target in resources + (SECRETS if postgres else ()):
        owned(kube, *target)
    for name in (workload, POLICY_APP):
        if name in apps:
            _delete(kube, "argocd", ARGO + "/" + name, cascade="orphan")
    if _applications(kube):
        raise SystemExit("Argo CD still has an Application. Stop before removing workloads.")
    for namespace, resource, manager in resources:
        if namespace == DB and resource == "job/migrate":
            _check_inventory(kube, APP)
        if owned(kube, namespace, resource, manager):
            _delete(kube, namespace, resource)
    for namespace, resource in _policies(kube, lock):
        _delete(kube, namespace, resource)
    if not postgres:
        assert_retired(kube)
        print("HTTP workload retired.")
        return
    _check_inventory(kube, DB, allow_claim=True)
    if kube("-n", DB, "get", "pod/postgres-0", "--ignore-not-found", "-o", "name").strip():
        raise SystemExit("Wait for postgres-0 to terminate before releasing storage.")

    if storage != _storage(kube):
        raise SystemExit("Storage changed during teardown. Recheck the claim and retry.")
    uid, volume = storage
    if uid:
        _delete(kube, DB, "pvc/" + CLAIM)
    if volume:
        kube("wait", "--for=delete", "pv/" + volume, "--timeout=4m")
    assert_retired(kube)
    for namespace, resource, manager in SECRETS:
        if owned(kube, namespace, resource, manager):
            _delete(kube, namespace, resource)
    print("Workloads retired. Verify the cloud disk inventory before cluster teardown.")


if __name__ == "__main__":
    from cluster_client import verified

    root, kube = verified()
    lock = release.load(root)
    retire(kube, kube.project, lock)
