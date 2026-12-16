"""Retire the disposable workload before Terraform removes its namespaces."""

import json
import sys


if __package__:
    from .cluster_client import owned
else:
    from cluster_client import owned

APP, DB = "lab-dev", "lab-dev-db"
ARGO = "applications.argoproj.io"
CLAIM = "data-postgres-0"
MANAGER = "kdp-bootstrap"
OWNER = "app.kubernetes.io/managed-by"
WORKLOADS = (
    (APP, "deployment/url-shortener", "argocd"),
    (APP, "service/url-shortener", "argocd"),
    (APP, "pod/probe", MANAGER),
    (APP, "configmap/probe-client", MANAGER),
    (DB, "job/migrate", MANAGER),
    (DB, "statefulset/postgres", MANAGER),
    (DB, "service/postgres", MANAGER),
)
SECRETS = (
    (APP, "secret/shortener-db", MANAGER),
    (DB, "secret/shortener-db", MANAGER),
    (DB, "secret/postgres-server", MANAGER),
)
INVENTORY = "deployments,replicasets,statefulsets,daemonsets,replicationcontrollers,cronjobs,jobs,pods,services,pvc"


def _applications(kube):
    # Before the initial Argo CD install its CRD does not exist.
    if not kube("get", "crd/" + ARGO, "--ignore-not-found", "-o", "name").strip():
        return []
    return json.loads(kube("-n", "argocd", "get", ARGO, "-o", "json"))["items"]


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


def assert_retired(kube):
    """Block namespace destruction on residual workload resources, even after a partial run."""
    if _applications(kube):
        raise SystemExit("Retire the Argo CD Applications first.")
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


def retire(kube, project):
    """Stop reconciliation, wait for dependent pods, then retire the single-use claim."""
    if not sys.stdin.isatty() or not project:
        raise SystemExit("Workload retirement requires a project and an interactive terminal.")
    print("Project", project, "will lose the dev API and PostgreSQL database.")
    print("Deleting data-postgres-0 permanently destroys all links and the underlying disk.")
    if input("Type the dev project ID to accept irreversible data loss: ") != project:
        raise SystemExit("Cancelled.")

    apps = _applications(kube)
    if apps:
        meta = apps[0]["metadata"]
        if (len(apps) != 1 or meta["name"] != "url-shortener" or meta.get("finalizers")
                or meta.get("labels", {}).get(OWNER) != MANAGER or apps[0]["spec"]["project"] != "delivery"):
            raise SystemExit("Review Argo CD Application ownership, project and finalizers.")

    # Inspect all named targets before the first deletion. Check ownership again at each step.
    storage = _storage(kube)
    for target in WORKLOADS + SECRETS:
        owned(kube, *target)
    if apps:
        _delete(kube, "argocd", ARGO + "/url-shortener", cascade="orphan")
    if _applications(kube):
        raise SystemExit("Argo CD still has an Application. Stop before removing workloads.")
    for namespace, resource, manager in WORKLOADS:
        if namespace == DB and resource == "job/migrate":
            _check_inventory(kube, APP)
        if owned(kube, namespace, resource, manager):
            _delete(kube, namespace, resource)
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

    _, kube = verified()
    retire(kube, kube.project)
