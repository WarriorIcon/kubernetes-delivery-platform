"""Verify the public release and prepare private manifests for manual kubectl commands."""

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
IMAGE = re.compile(rf"ghcr\.io/([a-z0-9][a-z0-9-]*/go-url-shortener)@({DIGEST})")
# Only query reviewed Git paths. Never derive request paths from the private filesystem.
SOURCES = ("a/kustomization.yaml", "b/kustomization.yaml", "base/kustomization.yaml",
           "base/deployment.yaml", "base/hpa.yaml", "base/service.yaml")
HTTP_SOURCES = ("Chart.yaml", "values.yaml", "values.schema.json", "release-b.yaml",
                "templates/deployment.yaml", "templates/service.yaml", "templates/hpa.yaml")
POLICY_DIR = "deploy/platform/network-policies"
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


def _binding(root, repo, image, workload="url-shortener"):
    if not isinstance(repo, str) or not REPO.fullmatch(repo):
        raise SystemExit("Use a public https://github.com/OWNER/REPOSITORY.git URL.")
    if workload not in ("url-shortener", "http-service"):
        raise SystemExit("Choose WORKLOAD=url-shortener or WORKLOAD=http-service.")
    if workload == "url-shortener" and (not isinstance(image, str) or not IMAGE.fullmatch(image)):
        raise SystemExit("Pin ghcr.io/OWNER/go-url-shortener by its lowercase sha256 digest.")
    try:
        revision = subprocess.check_output(
            ["git", "rev-parse", "--verify", "HEAD^{commit}"], cwd=root.parent,
            text=True, stderr=subprocess.DEVNULL,
        ).strip()
        if not re.fullmatch(r"[a-f0-9]{40}", revision):
            raise ValueError
    except (OSError, ValueError, subprocess.CalledProcessError):
        raise SystemExit("Run make release-ready from a Git checkout with a published commit.") from None
    if workload == "http-service":
        # Both digests live in the chart at this commit. No shortener or GHCR dependency.
        return {"repo": repo, "workload": workload, "revision": revision}
    return {"repo": repo, "image": image, "revision": revision}


def load(root: Path):
    """Read the private release lock without contacting the registry."""
    path = _runtime(root) / "release.json"
    try:
        data = json.loads(_read(path))
        if os.name == "posix" and stat.S_IMODE(path.stat().st_mode) != 0o600:
            raise ValueError
        if not isinstance(data, dict) or data != _binding(
                root, data["repo"], data.get("image"), data.get("workload", "url-shortener")):
            raise ValueError
        return data
    except (OSError, ValueError, KeyError, RecursionError):
        raise SystemExit("Missing or invalid private release.json. Check the reviewed revision and run make release-ready.") from None


def prepare(root: Path, repo: str, image: str, workload="url-shortener"):
    """Check anonymous access before exclusively creating the private release lock."""
    data = _binding(root, repo, image, workload)
    path = _runtime(root) / "release.json"
    if (path.exists() or path.is_symlink()) and load(root) != data:
        raise SystemExit("This run is already bound to a different release.")
    if "SSLKEYLOGFILE" in os.environ:
        raise SystemExit("Disable TLS key logging before checking the release.")
    public = REPO.fullmatch(repo)[1]
    try:
        folder, sources = ("http-service", HTTP_SOURCES) if workload == "http-service" else ("shortener", SOURCES)
        paths = [f"deploy/{folder}/{filename}" for filename in sources]
        paths.append(f"{POLICY_DIR}/{workload}.yaml")
        for source in paths:
            local = _read(root.parent / source)
            if _get("raw.githubusercontent.com", f"/{public}/{data['revision']}/{source}") != local:
                raise ValueError
    except (OSError, ValueError, http.client.HTTPException):
        raise SystemExit("Check that the workload and its network policies match the published GitHub commit at HEAD.") from None
    try:
        if workload == "url-shortener":
            _verify_image(*IMAGE.fullmatch(image).groups())
    except (OSError, ValueError, KeyError, TypeError, RecursionError, http.client.HTTPException):
        raise SystemExit("Cannot verify the public GHCR manifest. Check visibility, digest and Linux amd64 support.") from None

    if _binding(root, repo, image, workload) != data:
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


def stage_argo(root, lock, *, check=False):
    """Verify upstream CRDs and prepare both projects from the same release lock."""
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

    project = yaml.safe_load(_read(source / "project.yaml"))
    project["spec"]["sourceRepos"] = [lock["repo"]]
    http_service = lock.get("workload") == "http-service"
    template = "http-application.yaml" if http_service else "application.yaml"
    app = yaml.safe_load(_read(source / template))
    owner = "kdp-bootstrap"
    app["metadata"]["labels"] = {"app.kubernetes.io/managed-by": owner}
    spec = app["spec"]
    git = spec["source"]
    git.update(repoURL=lock["repo"], targetRevision=lock["revision"])
    if http_service:
        field = "/spec/source/helm/valueFiles"
        choices = {"a": ["values.yaml"], "b": ["release-b.yaml"]}
    else:
        git["kustomize"]["images"] = ["shortener.invalid/required-digest=" + lock["image"]]
        field = "/spec/source/path"
        choices = {"a": "deploy/shortener/a", "b": "deploy/shortener/b"}
    # The policy Application stays fixed across A/B transitions. Only the Go
    # example grants the controller any access in the database namespace.
    network = yaml.safe_load(_read(source / "network-application.yaml"))
    policy = network["spec"]["source"]
    policy.update(repoURL=lock["repo"], targetRevision=lock["revision"])
    policy["directory"]["include"] = lock.get("workload", "url-shortener") + ".yaml"
    network_project = yaml.safe_load(_read(source / "network-project.yaml"))
    network_project["spec"]["sourceRepos"] = [lock["repo"]]
    cluster = yaml.safe_load(_read(source / "cluster.yaml"))
    if not http_service:
        network_project["spec"]["destinations"].append({**spec["destination"], "namespace": "lab-dev-db"})
        cluster["stringData"]["namespaces"] = "lab-dev,lab-dev-db"

    for name, obj in (("project.yaml", project), ("application.yaml", app), ("cluster.yaml", cluster),
                      ("network-project.yaml", network_project), ("network-application.yaml", network)):
        files[name] = yaml.safe_dump(obj, sort_keys=False).encode()

    # kubectl sends the tests and a single release change in one atomic JSON Patch.
    for name, before, after in (("promote.yaml", "a", "b"), ("rollback.yaml", "b", "a")):
        expected = {**git, "helm": {"valueFiles": choices[before]}} if http_service else {**git, "path": choices[before]}
        changes = [
            {"op": "test", "path": "/metadata/labels/app.kubernetes.io~1managed-by", "value": owner},
            {"op": "test", "path": "/spec/project", "value": spec["project"]},
            {"op": "test", "path": "/spec/destination", "value": spec["destination"]},
            {"op": "test", "path": "/spec/source", "value": expected},
            {"op": "replace", "path": field, "value": choices[after]},
        ]
        files[name] = yaml.safe_dump(changes, sort_keys=False).encode()
    files["SHA256SUMS"] = "".join(f"{sha256(body).hexdigest()}  {name}\n" for name, body in files.items()).encode()

    # A rerun may complete interrupted preparation, but never overwrite an operator's changes.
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
    print("Review the cluster, both projects, policy and workload Applications, and release patches in", cache)


if __name__ == "__main__":
    os.umask(0o077)
    root = Path(__file__).resolve().parents[1] / "infra"
    if sys.argv[1:] not in ([], ["--check"]):
        sys.exit("Usage: release.py [--check]")
    check = bool(sys.argv[1:])
    changed = subprocess.run(
        ["git", "status", "--porcelain", "--untracked-files=all", "--", "infra", "deploy"],
        cwd=root.parent, stdout=subprocess.PIPE,
    )
    if changed.returncode or changed.stdout:
        sys.exit("Use infra/ and deploy/ from the reviewed public commit. Check git status.")
    lock = load(root) if check else prepare(
        root, os.environ.get("GITOPS_REPO", DEFAULT_REPO), os.environ.get("IMAGE", ""),
        os.environ.get("WORKLOAD", "url-shortener"),
    )
    try:
        stage_argo(root, lock, check=check)
    except (OSError, ValueError, KeyError, yaml.YAMLError, http.client.HTTPException):
        raise SystemExit("Check the private Argo CD inputs and access to the upstream release.") from None
    workload = lock.get("workload", "url-shortener")
    if check:
        print(workload)
    else:
        print("Verified", lock["repo"], lock["revision"], lock.get("image", workload))
