"""Bootstrap the private dev database independently of Argo CD."""

import base64
import json
from pathlib import Path
import re
import secrets
import subprocess
from string import Template
from tempfile import TemporaryDirectory

import yaml

if __package__:
    from . import release
else:
    import release


ROOT = Path(__file__).resolve().parents[1]
DB = "data-dev"
APP = "app-dev"
HOST = "postgres.data-dev.svc.cluster.local"
OWNER = "app.kubernetes.io/managed-by"
MANAGER = "kdp-bootstrap"
CLAIM_UID = "kdp-postgres-claim-uid"
FILES = ("ca.crt", "server.key", "server.crt", "app_password", "postgres_password")
SECRETS = ((DB, "postgres-server"), (DB, "application-db"), (APP, "application-db"))


def _openssl(directory, *args):
    try:
        return subprocess.check_output(
            ["openssl", *args], cwd=directory, stdin=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL, timeout=30,
        )
    except (OSError, subprocess.SubprocessError):
        raise SystemExit("Check OpenSSL and the private database certificates.") from None


def _generate(directory):
    # Publish a complete identity in one rename. The signing key never leaves scratch space.
    with TemporaryDirectory(dir=directory.parent) as tmp:
        root = Path(tmp)
        bundle = root / "identity"
        bundle.mkdir(mode=0o700)
        _openssl(root, "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-days", "90",
                 "-subj", "/CN=Dev PostgreSQL CA", "-addext", "basicConstraints=critical,CA:TRUE",
                 "-keyout", "ca.key", "-out", "identity/ca.crt")
        _openssl(root, "req", "-new", "-newkey", "rsa:2048", "-nodes", "-subj", "/CN=" + HOST,
                 "-keyout", "identity/server.key", "-out", "server.csr")
        (root / "extensions").write_text(
            f"subjectAltName=DNS:{HOST}\nbasicConstraints=CA:FALSE\nextendedKeyUsage=serverAuth\n"
        )
        _openssl(root, "x509", "-req", "-in", "server.csr", "-CA", "identity/ca.crt",
                 "-CAkey", "ca.key", "-set_serial", "1", "-days", "90", "-extfile", "extensions",
                 "-out", "identity/server.crt")
        for password in ("postgres_password", "app_password"):
            (bundle / password).write_text(secrets.token_urlsafe(32))
        for file in bundle.iterdir():
            file.chmod(0o600)
        bundle.rename(directory)


def _identity(private, occupied):
    private = Path(private)
    if (not private.is_absolute() or private.resolve() != private
            or any((p / ".git").exists() for p in (private, *private.parents))):
        raise SystemExit("Choose an unlinked private database directory outside Git.")
    directory = private / "identity"
    if directory.is_symlink():
        raise SystemExit("Unexpected link in the database directory.")
    if not directory.exists():
        if occupied:
            raise SystemExit("Restore the existing database identity before resuming.")
        private.mkdir(mode=0o700, parents=True, exist_ok=True)
        _generate(directory)

    # Never repair a partial bundle by silently replacing one of its credentials.
    if not directory.is_dir() or directory.stat().st_mode & 0o077:
        raise SystemExit("Protect the database identity directory with mode 0700.")
    for name in FILES:
        path = directory / name
        if path.is_symlink() or not path.is_file() or path.stat().st_mode & 0o077 or not path.stat().st_size:
            raise SystemExit("Restore the full private identity with file permissions 0600.")
    _openssl(directory, "verify", "-CAfile", "ca.crt", "-purpose", "sslserver",
             "-verify_hostname", HOST, "server.crt")
    if _openssl(directory, "pkey", "-in", "server.key", "-pubout") != _openssl(
        directory, "x509", "-in", "server.crt", "-pubkey", "-noout"
    ):
        raise SystemExit("The PostgreSQL key does not match the certificate.")
    return {name: (directory / name).read_bytes() for name in FILES}


def _get(kube, namespace, resource):
    text = kube("-n", namespace, "get", resource, "--ignore-not-found", "-o", "json")
    if not text.strip():
        return None
    result = json.loads(text)
    if result["metadata"].get("labels", {}).get(OWNER) != MANAGER:
        raise SystemExit(f"Refusing to adopt {namespace}/{resource}.")
    return result


def _create(kube, obj):
    # Create avoids the last-applied annotation. Never pass credentials as CLI arguments.
    kube("-n", obj["metadata"]["namespace"], "create", "-f", "-", "-o", "name", stdin=json.dumps(obj))


def _ensure_secrets(kube, existing, identity, hba):
    server = {k: identity[k] for k in ("server.crt", "server.key", "postgres_password")}
    server["pg_hba.conf"] = hba
    client = {k: identity[k] for k in ("ca.crt", "app_password")}
    missing = []
    for (namespace, name), obj in existing.items():
        files = server if name == "postgres-server" else client
        data = {key: base64.b64encode(value).decode() for key, value in files.items()}
        if obj is None:
            missing.append({
                "apiVersion": "v1", "kind": "Secret", "type": "Opaque", "immutable": True,
                "metadata": {"namespace": namespace, "name": name, "labels": {OWNER: MANAGER}},
                "data": data,
            })
        elif obj.get("data") != data or obj.get("immutable") is not True:
            raise SystemExit("Private identity and existing Secret differ. Check the original deployment.")
    for obj in missing:
        _create(kube, obj)


def _approved(path, revision):
    """Reject local substitutions and consume only the bytes from the pinned commit."""
    source = ROOT / path
    try:
        if (not re.fullmatch(r"[0-9a-f]{40}", revision) or source.resolve() != source
                or ROOT not in source.parents or not source.is_file()):
            raise ValueError
        body = subprocess.check_output(
            ["git", "--no-replace-objects", "cat-file", "blob", f"{revision}:{path}"],
            cwd=ROOT, stderr=subprocess.DEVNULL, timeout=10,
        )
        if source.read_bytes() == body:
            return body
    except (OSError, RuntimeError, ValueError, subprocess.SubprocessError):
        pass
    raise SystemExit(f"Expected {path} from the approved release commit.")


def _manifests(lock):
    """Bind one operator-managed instance to the application's reviewed migration Job."""
    if lock.get("postgres") is not True:
        raise SystemExit("Select an application with a reviewed PostgreSQL migration.")
    app = release.app_dir(lock["workload"])
    revision, image = lock["revision"], lock["image"]
    if not release.IMAGE.fullmatch(image):
        raise SystemExit("Use the verified application digest for migration.")
    # A migration receives the admin password. Check its image against Git independently.
    if yaml.safe_load(_approved(f"{app}/image.yaml", revision))["image"] != image:
        raise SystemExit("The migration digest differs from the approved application image.")
    job = yaml.safe_load(_approved(f"{app}/migrate.yaml", revision))
    container, = job["spec"]["template"]["spec"]["containers"]
    if not container.get("command"):
        raise SystemExit("Configure an explicit migration command before granting administrator access.")
    container["image"] = image
    # Only simple identifiers can be substituted into the server and pg_hba files.
    env = {item["name"]: item.get("value") for item in container["env"]}
    names = {key: env.get(key) for key in ("DATABASE_NAME", "DATABASE_USER")}
    if (not all(isinstance(v, str) and re.fullmatch(r"[a-z_][a-z0-9_]{0,62}", v) for v in names.values())
            or names["DATABASE_USER"] == "postgres" or names["DATABASE_USER"].startswith("pg_")):
        raise SystemExit("Review DATABASE_NAME and DATABASE_USER in the migration Job.")
    postgres = Template(_approved("kubernetes-baseline/databases/postgres.yaml", revision).decode()).substitute(names)
    hba = Template(_approved("kubernetes-baseline/databases/pg_hba.conf", revision).decode()).substitute(names)
    service, database = yaml.safe_load_all(postgres)
    return service, database, job, hba.encode()


def _bound_uid(claim):
    metadata = (claim or {}).get("metadata", {})
    uid = metadata.get("uid")
    if (not isinstance(uid, str) or not uid.strip() or metadata.get("deletionTimestamp")
            or claim.get("status", {}).get("phase") != "Bound"):
        raise SystemExit("Expected a bound, active PostgreSQL claim with a UID.")
    return uid


def _check_job(job, claim, expected, *, require_complete):
    if not job or job["metadata"].get("deletionTimestamp"):
        raise SystemExit("Expected the migration Job for this deployment.")
    pod = job["spec"]["template"]["spec"]
    approved = expected["spec"]["template"]["spec"]
    containers = pod["containers"]
    target, = approved["containers"]
    if len(containers) != 1 or any(containers[0].get(k) != target.get(k) for k in ("image", "command", "args")):
        raise SystemExit("The existing migration Job uses another digest or command. Review it first.")
    # Compare effective connection inputs, including projected Secret keys and paths.
    # Ignore scheduler defaults and resource adjustments made by GKE Autopilot.
    fields = ("env", "envFrom", "volumeMounts", "volumeDevices", "workingDir", "lifecycle")
    defaults = {"volumes": [], "initContainers": [], "hostAliases": [], "hostNetwork": False,
                "dnsPolicy": "ClusterFirst", "dnsConfig": None, "enableServiceLinks": True,
                "serviceAccountName": "default", "automountServiceAccountToken": None}
    if (any(containers[0].get(k) != target.get(k) for k in fields)
            or any(pod.get(k, v) != approved.get(k, v) for k, v in defaults.items())):
        raise SystemExit("The migration Job connection settings or Secret mounts differ from the approved Job.")
    if job["metadata"].get("annotations", {}).get(CLAIM_UID) != _bound_uid(claim):
        raise SystemExit("Migration Job does not match the current PostgreSQL claim. Review it before retry.")
    conditions = {c["type"] for c in job.get("status", {}).get("conditions", []) if c["status"] == "True"}
    if "Failed" in conditions:
        raise SystemExit("Inspect the failed migration. Resolve the cause and delete only job/migrate before retry.")
    if require_complete and "Complete" not in conditions:
        raise SystemExit("The migration Job has not completed.")


def verify_migration(kube, lock):
    """Require evidence of a successful migration on the current database volume."""
    _, _, expected, _ = _manifests(lock)
    job = _get(kube, DB, "job/migrate")
    claim = _get(kube, DB, "pvc/data-postgres-0")
    _check_job(job, claim, expected, require_complete=True)


def bootstrap(kube, private, lock):
    """Use the caller's verified GKE client. Only the migration Job gets both passwords."""
    service, database, job, hba = _manifests(lock)
    claim = _get(kube, DB, "pvc/data-postgres-0")
    existing_service = _get(kube, DB, "service/postgres")
    existing_db = _get(kube, DB, "statefulset/postgres")
    migration = _get(kube, DB, "job/migrate")
    if migration:
        _check_job(migration, claim, job, require_complete=False)
        if not existing_db:
            raise SystemExit("Review the existing migration Job and missing database resources.")
    try:
        existing = {(ns, name): _get(kube, ns, "secret/" + name) for ns, name in SECRETS}
        occupied = any((claim, existing_db, existing_service, migration, *existing.values()))
        identity = _identity(private, occupied)
        _ensure_secrets(kube, existing, identity, hba)
    except (subprocess.SubprocessError, ValueError, KeyError):
        raise SystemExit("Could not verify or create the private database Secrets.") from None

    if not existing_service:
        _create(kube, service)
    if not existing_db:
        _create(kube, database)
    kube("-n", DB, "rollout", "status", "statefulset/postgres", "--timeout=12m")
    if not migration:
        # StatefulSets reuse claim names. A replacement volume has a different UID.
        uid = _bound_uid(_get(kube, DB, "pvc/data-postgres-0"))
        job["metadata"].setdefault("annotations", {})[CLAIM_UID] = uid
        _create(kube, job)
    kube("-n", DB, "wait", "--for=condition=complete", "job/migrate", "--timeout=12m")
    _check_job(_get(kube, DB, "job/migrate"), _get(kube, DB, "pvc/data-postgres-0"),
               job, require_complete=True)


if __name__ == "__main__":
    import argparse
    from cluster_client import verified

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("bootstrap", "verify"))
    action = parser.parse_args().action
    root, kube = verified()
    lock = release.load(root)
    if action == "bootstrap":
        bootstrap(kube, release.private_dir(root.parent) / "database" / kube.project, lock)
    else:
        verify_migration(kube, lock)
    print("Migration complete for the current volume and approved image.")
