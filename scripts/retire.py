"""Detach Argo CD and retire the disposable workload before namespace removal."""

import json
from subprocess import run
import sys


if __package__:
    from . import release
    from .cluster_client import owned
else:
    import release
    from cluster_client import owned

APP, DB = "app-dev", "data-dev"
ARGO = "applications.argoproj.io"
SETS = "applicationsets.argoproj.io"
VPA = "verticalpodautoscalers.autoscaling.k8s.io"
CLAIM = "data-postgres-0"
MANAGER = "kdp-bootstrap"
OWNER = "app.kubernetes.io/managed-by"
POLICY_APP = "network-policy"
ROOT_APP = "kdp-root"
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


def _applications(kube, resource=ARGO):
    # Before the initial Argo CD install its CRD does not exist.
    if not kube("get", "crd/" + resource, "--ignore-not-found", "-o", "name").strip():
        return []
    return json.loads(kube("-n", "argocd", "get", resource, "-o", "json"))["items"]


def _matches_release(apps, workload, lock):
    """All remaining Applications must belong to one approved release phase."""
    phases = ("network", "a", "b") if lock["candidate"] else ("network", "a")
    for phase in phases:
        root = release.root_source(lock, phase)
        expected = release.expected_sources(root, {name: src for name, (_, src) in apps.items()})
        if all(name in expected and source == expected[name] for name, (_, source) in apps.items()):
            return True
    return False


def _generator(kube, lock):
    sets = _applications(kube, SETS)
    if not sets:
        return None
    if len(sets) != 1 or "tracked" not in lock:
        raise SystemExit("Unexpected ApplicationSet. Review the cluster before retirement.")
    item = sets[0]
    meta = item["metadata"]
    expected, = (o for o in release.children(release.root_source(lock, "a")) if o["kind"] == "ApplicationSet")
    tracking = "kdp-root:argoproj.io/ApplicationSet:argocd/dev-image"
    if (meta.get("namespace") != "argocd" or meta.get("name") != "dev-image" or not meta.get("uid")
            or meta.get("ownerReferences") or meta.get("finalizers") or meta.get("deletionTimestamp")
            or meta.get("labels", {}).get(OWNER) != MANAGER or item.get("spec") != expected["spec"]
            or meta.get("annotations", {}).get("argocd.argoproj.io/tracking-id") != tracking):
        raise SystemExit("Check the ApplicationSet owner and source before retirement.")
    return meta["uid"]


def _check_applications(kube, workload, lock):
    # Missing Applications are allowed during partial installation or a teardown retry.
    projects = {ROOT_APP: "platform-root", workload: "delivery", POLICY_APP: "platform-network"}
    for name in lock.get("additional", {}):
        projects.update({name: "delivery", "net-" + name: "platform-network"})
    generator = _generator(kube, lock)
    apps = {}
    for app in _applications(kube):
        meta, spec = app["metadata"], app["spec"]
        name = meta["name"]
        namespace = "argocd" if name == ROOT_APP else APP
        tracking = None if name == ROOT_APP else f"{ROOT_APP}:argoproj.io/Application:argocd/{name}"
        owners = meta.get("ownerReferences", [])
        if name == workload and "tracked" in lock:
            tracking = None
            if generator:
                if (len(owners) != 1 or owners[0].get("kind") != "ApplicationSet"
                        or owners[0].get("uid") != generator or not owners[0].get("controller")):
                    raise SystemExit("Inspect the generated Application owner.")
                owners = []
            if meta.get("labels", {}).get("kdp-release") != "dev-image":
                raise SystemExit("Missing tracked release label.")
        operation = (app.get("status") or {}).get("operationState")
        phase = (operation or {}).get("phase")
        if app.get("operation") is not None or phase in ("Running", "Terminating") or meta.get("deletionTimestamp"):
            raise SystemExit("Wait for the active Argo CD operation or deletion to finish.")
        if (name not in projects or name in apps or not meta.get("uid") or meta.get("namespace") != "argocd"
                or meta.get("finalizers") or owners or (meta.get("labels") or {}).get(OWNER) != MANAGER
                or (meta.get("annotations") or {}).get("argocd.argoproj.io/tracking-id") != tracking
                or spec.get("project") != projects[name] or spec.get("sources")
                or spec.get("destination") != {"server": "https://kubernetes.default.svc", "namespace": namespace}):
            raise SystemExit("Review Argo CD Application ownership, project, release and finalizers.")
        apps[name] = meta["uid"], spec.get("source")
    if apps and not _matches_release(apps, workload, lock):
        raise SystemExit("Review the Application sources for the selected workload and release phase.")
    if generator:
        apps["dev-image"] = generator, None
    return apps


def _policies(kube, lock=None):
    """Keep the operator baseline and refuse to remove unrecognized exceptions."""
    allowed = {(APP, "client-to-http")} if lock else set()
    if lock:
        allowed.update((APP, name + "-client-to-http") for name in lock.get("additional", {}))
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
            owner = POLICY_APP if namespace == DB or name == "client-to-http" else "net-" + name.removesuffix("-client-to-http")
            tracking = f"{owner}:networking.k8s.io/NetworkPolicy:{namespace}/{name}"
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
    if _applications(kube) or _applications(kube, SETS):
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
    names = release.services(lock)
    resources = tuple(target for name in names for target in managed_resources(name)) + (DATABASE if postgres else ())
    print("Retiring", ", ".join(names), "in project", project)
    if postgres:
        print("Deleting data-postgres-0 permanently destroys the database and the underlying disk.")
    if input("Type the project ID to remove these workloads and any database disk (project stays): ") != project:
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
    # Stop parent reconciliation first. Recheck child identities after each blocking delete.
    policies = [POLICY_APP, *("net-" + name for name in names[1:])]
    for name in (ROOT_APP, "dev-image", *names, *policies):
        if name in apps:
            if _check_applications(kube, workload, lock) != apps:
                raise SystemExit("Applications changed during retirement. Inspect the remaining resources.")
            # Orphan generated Applications before deleting them individually.
            kind = SETS if name == "dev-image" else ARGO
            _delete(kube, "argocd", kind + "/" + name, cascade="orphan")
            del apps[name]
    if _applications(kube) or _applications(kube, SETS):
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

    uid, volume = storage
    if uid:
        # Check all namespaces again before releasing the only copy of the data.
        run(["bash", "scripts/namespaces.sh", "inspect", "--before-pvc"], check=True)
    if storage != _storage(kube):
        raise SystemExit("Storage changed during teardown. Recheck the claim and retry.")
    if uid:
        # A replacement claim with the same name must survive a stale deletion request.
        options = {"apiVersion": "v1", "kind": "DeleteOptions", "preconditions": {"uid": uid}}
        kube("delete", "--raw", f"/api/v1/namespaces/{DB}/persistentvolumeclaims/{CLAIM}",
             "-f", "-", stdin=json.dumps(options))
        kube("-n", DB, "wait", "--for=delete", "pvc/" + CLAIM, "--timeout=3m")
    if volume:
        kube("wait", "--for=delete", "pv/" + volume, "--timeout=4m")
    assert_retired(kube)
    for namespace, resource, manager in SECRETS:
        if owned(kube, namespace, resource, manager):
            _delete(kube, namespace, resource)
    print("Workloads retired. Verify the cloud disk inventory before cluster teardown.")


if __name__ == "__main__":
    from cluster_client import verified

    root, kube = verified(retiring=True)
    lock = release.load(root, recovery=not (release.private_dir(root.parent) / "release.json").exists())
    retire(kube, kube.project, lock)
