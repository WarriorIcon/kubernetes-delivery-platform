"""Bootstrap the private dev database independently of Argo CD."""

import base64
import json
from pathlib import Path
import re
import secrets
import subprocess
from tempfile import TemporaryDirectory

import yaml


SOURCE = Path(__file__).resolve().parents[1] / "deploy/database"
DB = "lab-dev-db"
APP = "lab-dev"
HOST = "postgres.lab-dev-db.svc.cluster.local"
OWNER = "app.kubernetes.io/managed-by"
MANAGER = "kdp-bootstrap"
CLAIM_UID = "kdp-postgres-claim-uid"
FILES = ("ca.crt", "server.key", "server.crt", "app_password", "postgres_password")
SECRETS = ((DB, "postgres-server"), (DB, "shortener-db"), (APP, "shortener-db"))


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


def _ensure_secrets(kube, existing, identity):
    server = {k: identity[k] for k in ("server.crt", "server.key", "postgres_password")}
    server["pg_hba.conf"] = (SOURCE / "pg_hba.conf").read_bytes()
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


def _check_image(image):
    if not re.fullmatch(r"ghcr\.io/[a-z0-9][a-z0-9-]*/go-url-shortener@sha256:[a-f0-9]{64}", image):
        raise SystemExit("Use the verified GHCR shortener digest for migration.")


def _bound_uid(claim):
    metadata = (claim or {}).get("metadata", {})
    uid = metadata.get("uid")
    if (not isinstance(uid, str) or not uid.strip() or metadata.get("deletionTimestamp")
            or claim.get("status", {}).get("phase") != "Bound"):
        raise SystemExit("Expected a bound, active PostgreSQL claim with a UID.")
    return uid


def _check_job(job, claim, image, *, require_complete):
    if not job or job["metadata"].get("deletionTimestamp"):
        raise SystemExit("Expected the migration Job for this deployment.")
    containers = job["spec"]["template"]["spec"]["containers"]
    if len(containers) != 1 or containers[0]["image"] != image or containers[0].get("command") != ["/migrate"]:
        raise SystemExit("The existing migration Job uses another digest or command. Review it first.")
    if job["metadata"].get("annotations", {}).get(CLAIM_UID) != _bound_uid(claim):
        raise SystemExit("Migration Job does not match the current PostgreSQL claim. Review it before retry.")
    conditions = {c["type"] for c in job.get("status", {}).get("conditions", []) if c["status"] == "True"}
    if "Failed" in conditions:
        raise SystemExit("Inspect the failed migration. Resolve the cause and delete only job/migrate before retry.")
    if require_complete and "Complete" not in conditions:
        raise SystemExit("The migration Job has not completed.")


def verify_migration(kube, image):
    """Require evidence of a successful migration on the current database volume."""
    _check_image(image)
    job = _get(kube, DB, "job/migrate")
    claim = _get(kube, DB, "pvc/data-postgres-0")
    _check_job(job, claim, image, require_complete=True)


def bootstrap(kube, private, image):
    """Use the caller's verified GKE client. Only the migration Job gets both passwords."""
    _check_image(image)
    service, database = yaml.safe_load_all((SOURCE / "postgres.yaml").read_text())
    job = yaml.safe_load((SOURCE / "migrate.yaml").read_text())
    job["spec"]["template"]["spec"]["containers"][0]["image"] = image
    claim = _get(kube, DB, "pvc/data-postgres-0")
    existing_service = _get(kube, DB, "service/postgres")
    existing_db = _get(kube, DB, "statefulset/postgres")
    migration = _get(kube, DB, "job/migrate")
    if migration:
        _check_job(migration, claim, image, require_complete=False)
        if not existing_db:
            raise SystemExit("Review the existing migration Job and missing database resources.")
    try:
        existing = {(ns, name): _get(kube, ns, "secret/" + name) for ns, name in SECRETS}
        occupied = any((claim, existing_db, existing_service, migration, *existing.values()))
        identity = _identity(private, occupied)
        _ensure_secrets(kube, existing, identity)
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
    verify_migration(kube, image)


if __name__ == "__main__":
    import argparse
    from cluster_client import verified
    import release

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("bootstrap", "verify"))
    action = parser.parse_args().action
    root, kube = verified()
    lock = release.load(root)
    if "image" not in lock:
        raise SystemExit("The HTTP starter does not use a database.")
    image = lock["image"]
    if action == "bootstrap":
        bootstrap(kube, release.private_dir(root.parent) / "database" / kube.project, image)
    else:
        verify_migration(kube, image)
    print("Migration complete for the current volume and approved image.")
