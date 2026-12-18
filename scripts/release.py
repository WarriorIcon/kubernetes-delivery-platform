"""Verify the public release and prepare the private Argo CD root Application."""

from hashlib import sha256
import http.client
import json
import os
from pathlib import Path
import re
import stat
import sys
import subprocess
import time
from urllib.parse import urlencode

import yaml

if __package__:
    from .identity import private_dir
else:
    from identity import private_dir


DEFAULT_REPO = "https://github.com/WarriorIcon/kubernetes-delivery-platform.git"
REPO = re.compile(r"https://github\.com/([A-Za-z0-9][A-Za-z0-9-]{0,38}/[A-Za-z0-9_-][A-Za-z0-9_.-]{0,99})\.git")
DIGEST = r"sha256:[a-f0-9]{64}"
NAME = re.compile(r"[a-z](?:[a-z0-9-]{0,51}[a-z0-9])?")
IMAGE = re.compile(rf"([a-z0-9.-]+(?::[0-9]+)?/[a-z0-9._/-]+)@({DIGEST})")
CHART = "deploy/charts/http-service"
OVERLAYS = "deploy/kubernetes-baseline/network-policies/overlays"
MANIFESTS = ("application/vnd.oci.image.manifest.v1+json", "application/vnd.docker.distribution.manifest.v2+json")
INDEXES = ("application/vnd.oci.image.index.v1+json", "application/vnd.docker.distribution.manifest.list.v2+json")


def _get(host, path, **headers):
    # HTTPSConnection never follows redirects or consults Docker and Git credentials.
    for attempt in range(2):
        connection = http.client.HTTPSConnection(host, timeout=10)
        try:
            connection.request("GET", path, headers=headers)
            response = connection.getresponse()
            if response.status == 200:
                body = response.read(4_000_001)
                if not body or len(body) > 4_000_000:
                    raise ValueError
                return body
            if response.status not in (429, 500, 502, 503, 504):
                raise ValueError
        except (TimeoutError, ConnectionError):
            pass
        finally:
            connection.close()
        if attempt == 0:
            time.sleep(1)
    raise ValueError


def _descriptor(value):
    return (isinstance(value, dict) and isinstance(value.get("digest"), str)
            and re.fullmatch(DIGEST, value["digest"]))


def _verify_image(package, digest):
    query = urlencode({"service": "ghcr.io", "scope": f"repository:{package}:pull"})
    token = json.loads(_get("ghcr.io", "/token?" + query))["token"]
    if not re.fullmatch(r"[A-Za-z0-9._~+/-]+=*", token):
        raise ValueError
    body = _get("ghcr.io", f"/v2/{package}/manifests/{digest}",
                Accept=", ".join(MANIFESTS + INDEXES), Authorization="Bearer " + token)
    if "sha256:" + sha256(body).hexdigest() != digest:
        raise ValueError
    manifest = json.loads(body)
    if not isinstance(manifest, dict) or manifest.get("schemaVersion") != 2:
        raise ValueError
    if manifest.get("mediaType") in INDEXES:
        for entry in manifest.get("manifests", []):
            if _descriptor(entry) and isinstance(entry.get("platform"), dict):
                platform = entry["platform"]
                if platform.get("os") == "linux" and platform.get("architecture") == "amd64":
                    return
    # Single-image manifests store the platform in the config blob. The publisher
    # verifies Linux amd64 before pushing and tests the exact image by digest.
    elif manifest.get("mediaType") in MANIFESTS and _descriptor(manifest.get("config")):
        layers = manifest.get("layers")
        if isinstance(layers, list) and layers and all(map(_descriptor, layers)):
            return
    raise ValueError


def _read(path):
    if path.resolve() != path.absolute() or not path.is_file():
        raise ValueError
    return path.read_bytes()


def _runtime(root):
    """Keep generated files outside the checkout. Refuse linked directories."""
    directory = private_dir(root.parent)
    try:
        if directory.resolve() != directory:
            raise ValueError
        directory.mkdir(mode=0o700, parents=True, exist_ok=True)
        if os.name == "posix" and directory.stat().st_mode & 0o077:
            raise ValueError
    except (OSError, RuntimeError, ValueError):
        raise SystemExit(f"Expected a private directory at {directory} (mode 0700, no symlinks).") from None
    return directory


def app_dir(workload):
    if (not isinstance(workload, str) or not NAME.fullmatch(workload)
            or workload in {"kdp-root", "network-policy", "probe", "http-client", "kubernetes"}):
        raise SystemExit("Use an application DNS label starting with a letter, up to 53 characters.")
    return f"deploy/applications/{workload}"


def value_files(workload, phase):
    directory = "../../applications/" + workload
    files = [directory + "/values.yaml"]
    if phase == "b":
        files.append(directory + "/release-b.yaml")
    return files


def _binding(root, repo, workload):
    if not isinstance(repo, str) or not REPO.fullmatch(repo):
        raise SystemExit("Use a public https://github.com/OWNER/REPOSITORY.git URL.")
    app = root.parent / app_dir(workload)
    try:
        revision = subprocess.check_output(
            ["git", "rev-parse", "--verify", "HEAD^{commit}"], cwd=root.parent,
            text=True, stderr=subprocess.DEVNULL,
        ).strip()
        if not re.fullmatch(r"[a-f0-9]{40}", revision):
            raise ValueError
        values = yaml.safe_load(_read(app / "values.yaml"))
        candidate = app / "release-b.yaml"
        overlay = yaml.safe_load(_read(candidate)) if candidate.exists() else {}
        image = values["image"]
        other = overlay.get("image", image)
        for ref in (image, other):
            if not IMAGE.fullmatch(ref) or ".." in ref or "//" in ref:
                raise ValueError
        postgres = (app / "migrate.yaml").is_file()
        if postgres != (root.parent / OVERLAYS / workload / "postgres.yaml").is_file():
            raise ValueError
    except (OSError, ValueError, KeyError, TypeError, AttributeError, yaml.YAMLError, subprocess.CalledProcessError):
        raise SystemExit("Check the Git revision, application values, pinned images and optional migration policy.") from None
    return {"repo": repo, "workload": workload, "revision": revision, "postgres": postgres,
            "image": image, "candidate": other if candidate.exists() else None}


def sources(root, data):
    """Enumerate only release inputs, never arbitrary working-directory paths."""
    workload = data["workload"]
    directory = app_dir(workload)
    paths = [f"{directory}/values.yaml", "deploy/argocd/root/Chart.yaml",
             "deploy/argocd/root/templates/applications.yaml"]
    if data["candidate"]:
        paths.append(f"{directory}/release-b.yaml")
    paths += [f"{CHART}/{f}" for f in ("Chart.yaml", "values.yaml", "values.schema.json",
              "templates/deployment.yaml", "templates/service.yaml", "templates/hpa.yaml")]
    paths += ["deploy/kubernetes-baseline/network-policies/base/kustomization.yaml", "deploy/kubernetes-baseline/network-policies/base/client-to-http.yaml",
              f"{OVERLAYS}/{workload}/kustomization.yaml"]
    if data["postgres"]:
        paths += [f"{directory}/migrate.yaml", "deploy/database/postgres.yaml", "deploy/database/pg_hba.conf",
                  f"{OVERLAYS}/{workload}/postgres.yaml"]
    return paths


def load(root: Path):
    """Read the private release lock without contacting the registry."""
    path = _runtime(root) / "release.json"
    try:
        data = json.loads(_read(path))
        if os.name == "posix" and stat.S_IMODE(path.stat().st_mode) != 0o600:
            raise ValueError
        if (not isinstance(data, dict) or not isinstance(data.get("postgres"), bool)
                or data != _binding(root, data["repo"], data["workload"])):
            raise ValueError
        return data
    except (OSError, ValueError, KeyError, RecursionError):
        raise SystemExit("Missing or invalid private release.json. Check the reviewed revision and run make release-ready.") from None


def prepare(root: Path, repo: str, workload="http-service"):
    """Check anonymous access before exclusively creating the private release lock."""
    data = _binding(root, repo, workload)
    path = _runtime(root) / "release.json"
    if (path.exists() or path.is_symlink()) and load(root) != data:
        raise SystemExit("This run is already bound to a different release.")
    if "SSLKEYLOGFILE" in os.environ:
        raise SystemExit("Disable TLS key logging before checking the release.")
    public = REPO.fullmatch(repo)[1]
    try:
        for source in sources(root, data):
            local = _read(root.parent / source)
            if _get("raw.githubusercontent.com", f"/{public}/{data['revision']}/{source}") != local:
                raise ValueError
    except (OSError, ValueError, http.client.HTTPException):
        raise SystemExit("Check that the workload and its network policies match the published GitHub commit at HEAD.") from None
    try:
        for ref in {data["image"], data["candidate"]}:
            if ref and ref.startswith("ghcr.io/"):
                package, digest = ref.removeprefix("ghcr.io/").split("@")
                _verify_image(package, digest)
    except (OSError, ValueError, KeyError, TypeError, RecursionError, http.client.HTTPException):
        raise SystemExit("Cannot verify the public GHCR manifest. Check visibility, digest and Linux amd64 support.") from None

    if _binding(root, repo, workload) != data:
        raise SystemExit("HEAD changed during release verification. Review the new commit and retry.")
    try:
        with os.fdopen(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w") as stream:
            json.dump(data, stream, indent=2)
            stream.write("\n")
    except FileExistsError:
        if load(root) != data:
            raise SystemExit("This run is already bound to a different release.")
    except OSError:
        raise SystemExit("Could not create the private release lock.") from None
    return data


def guarded_patch(app, expected, path, value):
    """Reject a stale release, different owner, project or cluster in the same API call."""
    return [
        {"op": "test", "path": "/metadata/labels/app.kubernetes.io~1managed-by", "value": "kdp-bootstrap"},
        {"op": "test", "path": "/spec/project", "value": app["spec"]["project"]},
        {"op": "test", "path": "/spec/destination", "value": app["spec"]["destination"]},
        {"op": "test", "path": "/spec/source", "value": expected},
        {"op": "replace", "path": path, "value": value},
    ]


def check_update(root, lock, other):
    """Check both directions from the trusted checkout before accepting any new code."""
    if not re.fullmatch(r"[0-9a-f]{40}", other):
        raise SystemExit("Use a full Git commit SHA.")
    directory = app_dir(lock["workload"])
    allowed = {f"{directory}/release-b.yaml"}
    if not lock["postgres"]:
        allowed.add(f"{directory}/values.yaml")
    git = ["git", "--no-replace-objects"]
    try:
        changed = subprocess.check_output(
            [*git, "diff", "--no-ext-diff", "--no-textconv", "--no-renames", "--name-only",
             lock["revision"], other, "--"], cwd=root.parent, text=True,
        ).splitlines()
        if not changed or not set(changed) <= allowed:
            raise ValueError
        # Reject symlinks, executable values and a missing primary values file.
        entries = subprocess.check_output(
            [*git, "ls-tree", other, "--", directory + "/values.yaml", directory + "/release-b.yaml"],
            cwd=root.parent, text=True,
        ).splitlines()
        if (not any(row.endswith("\t" + directory + "/values.yaml") for row in entries)
                or not all(row.startswith("100644 blob ") for row in entries)):
            raise ValueError
    except (subprocess.CalledProcessError, ValueError):
        raise SystemExit("Expected only application values changes. Check the commit range and migration.") from None


def root_source(lock, phase):
    """One parent controls both children. The network must converge before the workload."""
    if phase not in ("network", "a", "b") or (phase == "b" and not lock["candidate"]):
        raise SystemExit("The selected phase is unavailable in this release.")
    source = Path(__file__).resolve().parents[1] / "deploy/argocd"
    common = {"repoURL": lock["repo"], "targetRevision": lock["revision"]}
    workload = lock["workload"]
    network = yaml.safe_load(_read(source / "network-application.yaml"))
    network["spec"]["source"] = {**common, "path": f"{OVERLAYS}/{workload}"}
    children = {"network": network}
    if phase != "network":
        app = yaml.safe_load(_read(source / "application.yaml"))
        app["metadata"].update(name=workload, labels={"app.kubernetes.io/managed-by": "kdp-bootstrap"})
        app["spec"]["source"] = {**common, "path": CHART, "helm": {"valueFiles": value_files(workload, phase)}}
        children["workload"] = app
    return {**common, "path": "deploy/argocd/root", "helm": {"valuesObject": children}}


def verify_sync(lock, phase, items):
    """Verify desired and compared sources together in one Argo CD Application list."""
    apps = {obj["metadata"]["name"]: obj for obj in items}
    # Network checks run both before deploy and before promoting a healthy A.
    phases = ("network", "a", "b") if phase == "current" else (phase,)
    for selected in phases:
        if selected == "b" and not lock["candidate"]:
            continue
        parent = root_source(lock, selected)
        if apps.get("kdp-root", {}).get("spec", {}).get("source") == parent:
            break
    else:
        raise SystemExit("The root Application does not select the expected release.")

    expected = {"kdp-root": parent}
    for child in parent["helm"]["valuesObject"].values():
        expected[child["metadata"]["name"]] = child["spec"]["source"]
    if apps.keys() != expected.keys() or len(items) != len(expected):
        raise SystemExit("Check the Applications managed by kdp-root.")
    for name, source in expected.items():
        app = apps[name]
        spec, status = app["spec"], app["status"]
        sync = status["sync"]
        compared = sync["comparedTo"]
        # Whole-source equality includes the ordered values files and any overrides.
        if (spec.get("sources") or compared.get("sources") or app.get("operation") is not None
                or spec.get("source") != source or compared.get("source") != source
                or sync.get("revision") != lock["revision"] or sync.get("status") != "Synced"
                or (name != "kdp-root" and status.get("health", {}).get("status") != "Healthy")):
            raise SystemExit(f"Check {name}. Expected the reconciled {selected} release with no active sync.")
    return selected


def revision_patch(root, lock, previous):
    """Move the parent and both child Git sources together after a values-only review."""
    check_update(root, lock, previous)
    parent = yaml.safe_load(_read(_runtime(root) / "argo-install/root.yaml"))
    expected = root_source({**lock, "revision": previous}, "a")
    return guarded_patch(parent, expected, "/spec/source", root_source(lock, "a"))


def stage_argo(root, lock, *, check=False):
    """Verify upstream CRDs and prepare the restricted projects from the same release lock."""
    source = root.parent / "deploy/argocd"
    cache = _runtime(root) / "argo-install"
    if cache.is_symlink():
        raise SystemExit("Refusing a linked Argo CD directory.")
    pins = yaml.safe_load(_read(source / "upstream.yaml"))
    files = {}
    for name, checksum in pins["sha256"].items():
        path = cache / Path(name).name
        url = f"/argoproj/argo-cd/{pins['version']}/manifests/{name}"
        if check and not path.exists():
            raise SystemExit("Missing Argo CD files. Run make release-ready.")
        body = _read(path) if path.exists() else _get("raw.githubusercontent.com", url)
        if sha256(body).hexdigest() != checksum:
            raise SystemExit(f"Argo CD checksum failed for {name}.")
        files[path.name] = body

    initial = root_source(lock, "network")
    parent = yaml.safe_load(_read(source / "root-application.yaml"))
    parent["spec"]["source"] = initial
    children = root_source(lock, "a")["helm"]["valuesObject"]
    app, network = children["workload"], children["network"]
    cluster = yaml.safe_load(_read(source / "cluster.yaml"))
    objects = {"cluster.yaml": cluster, "root.yaml": parent,
               "application.yaml": app, "network-application.yaml": network}
    for name in ("root-project.yaml", "network-project.yaml", "project.yaml"):
        obj = yaml.safe_load(_read(source / name))
        obj["spec"]["sourceRepos"] = [lock["repo"]]
        objects[name] = obj
    if lock["postgres"]:
        objects["network-project.yaml"]["spec"]["destinations"].append(
            {**app["spec"]["destination"], "namespace": "data-dev"}
        )
        cluster["stringData"]["namespaces"] += ",data-dev"

    # Replace the parent only after the API verifies its owner and complete previous source.
    phases = [("deploy.yaml", "network", "a")]
    if lock["candidate"]:
        phases += [("promote.yaml", "a", "b"), ("rollback.yaml", "b", "a")]
    for name, before, after in phases:
        objects[name] = guarded_patch(parent, root_source(lock, before), "/spec/source", root_source(lock, after))
    for name, obj in objects.items():
        files[name] = yaml.safe_dump(obj, sort_keys=False).encode()
    files["SHA256SUMS"] = "".join(f"{sha256(body).hexdigest()}  {name}\n" for name, body in files.items()).encode()

    # A rerun may complete interrupted preparation, but never overwrite an operator's changes.
    if not lock["candidate"] and any((cache / name).exists() for name in ("promote.yaml", "rollback.yaml")):
        raise SystemExit("Stale candidate patches in the private release directory.")
    if check:
        if any(_read(cache / name) != body for name, body in files.items()):
            raise SystemExit("Unexpected Argo CD inputs. Inspect the release before continuing.")
        return
    cache.mkdir(mode=0o700, exist_ok=True)
    for name, body in files.items():
        path = cache / name
        if path.exists():
            if _read(path) != body:
                raise SystemExit(f"Unexpected changes to {path}. Inspect before continuing.")
        else:
            with path.open("xb") as stream:
                stream.write(body)
    print("Review the cluster, projects, parent and child Applications, and release patches in", cache)


if __name__ == "__main__":
    os.umask(0o077)
    root = Path(__file__).resolve().parents[1] / "infra"
    repin = len(sys.argv) == 3 and sys.argv[1] == "--repin"
    preflight = len(sys.argv) == 3 and sys.argv[1] == "--check-update"
    sync = len(sys.argv) == 3 and sys.argv[1] == "--verify-sync" and sys.argv[2] in ("current", "a", "b")
    if not repin and not preflight and not sync and sys.argv[1:] not in ([], ["--check"]):
        sys.exit("Usage: release.py [--check | --verify-sync current|a|b | --check-update NEW_SHA | --repin OLD_SHA]")
    check = bool(sys.argv[1:])
    changed = subprocess.run(
        ["git", "status", "--porcelain", "--untracked-files=all", "--", "infra", "deploy"],
        cwd=root.parent, stdout=subprocess.PIPE,
    )
    if changed.returncode or changed.stdout:
        sys.exit("Use infra/ and deploy/ from the reviewed public commit. Check git status.")
    lock = load(root) if check else prepare(
        root, os.environ.get("GITOPS_REPO", DEFAULT_REPO), os.environ.get("WORKLOAD", "http-service"),
    )
    try:
        stage_argo(root, lock, check=check)
    except (OSError, ValueError, KeyError, yaml.YAMLError, http.client.HTTPException):
        raise SystemExit("Check the private Argo CD inputs and access to the upstream release.") from None
    workload = lock["workload"]
    if sync:
        try:
            selected = verify_sync(lock, sys.argv[2], json.load(sys.stdin)["items"])
        except (KeyError, ValueError, TypeError, AttributeError):
            sys.exit("Missing or incomplete Argo CD Application status.")
        print(f"Verified kdp-root and its children at {lock['revision']} (release {selected}).")
    elif preflight:
        check_update(root, lock, sys.argv[2])
        print("Verified values-only change for", workload, sys.argv[2])
    elif repin:
        print(json.dumps(revision_patch(root, lock, sys.argv[2])))
    elif check:
        print(workload, "postgres" if lock["postgres"] else "stateless")
    else:
        print("Verified", lock["repo"], lock["revision"], workload, lock["image"])
