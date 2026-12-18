"""Verify the public release and prepare the private Argo CD root Application."""

from functools import lru_cache
from hashlib import sha256
from copy import deepcopy
import http.client
import math
import json
import os
from pathlib import Path
from string import Template
import re
import stat
import sys
import subprocess
import tempfile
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
CHART = "helm/charts/http-application"
ROOT_CHART = "helm/charts/app-of-apps"
ROOT_TEMPLATE = "argocd/bootstrap/root-application.yaml.in"
OVERLAYS = "kubernetes-baseline/network-policies/overlays"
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
            or workload.startswith("net-") or workload in {"dev-image", "kdp-root", "network-policy", "probe", "http-client", "kubernetes"}):
        raise SystemExit("Use an application DNS label starting with a letter, up to 53 characters.")
    return f"applications/{workload}/dev"


def candidate_file(workload):
    return f"examples/release-a-b/{workload}/release-b.yaml"


def _binding(root, repo, workload, extras=(), track=False):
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
        pin = yaml.safe_load(_read(app / "image.yaml"))
        if not isinstance(values, dict) or "image" in values:
            raise SystemExit(f"Keep settings in {app_dir(workload)}/values.yaml and the image in image.yaml.")
        if not isinstance(pin, dict) or set(pin) != {"image"}:
            raise SystemExit(f"Only the image field belongs in {app_dir(workload)}/image.yaml.")
        image = pin["image"]
        candidate = root.parent / candidate_file(workload)
        has_candidate = not track and candidate.is_file()
        overlay = yaml.safe_load(_read(candidate)) if has_candidate else {}
        other = overlay.get("image", image)
        for ref in (image, other):
            if not IMAGE.fullmatch(ref) or ".." in ref or "//" in ref:
                raise ValueError
        postgres = (app / "migrate.yaml").is_file()
        if postgres != (root.parent / OVERLAYS / workload / "postgres.yaml").is_file():
            raise ValueError
    except (OSError, ValueError, KeyError, TypeError, AttributeError, yaml.YAMLError, subprocess.CalledProcessError):
        raise SystemExit("Check the Git revision, dev/values.yaml, dev/image.yaml, optional release B and migration policy.") from None
    result = {"repo": repo, "workload": workload, "revision": revision, "postgres": postgres,
              "image": image, "candidate": other if has_candidate else None}
    if track:
        # The live ApplicationSet can advance only the digest in this approved repository.
        result["tracked"] = image
    if extras:
        more = {}
        for name in extras:
            sibling = _binding(root, repo, name)
            if name in more or name == workload or sibling["postgres"] or sibling["revision"] != revision:
                raise SystemExit("Use unique names. Only the primary service may use PostgreSQL.")
            more[name] = sibling["image"]
        result["additional"] = more
    return result


def services(lock):
    return [lock["workload"], *lock.get("additional", {})]


def rebind(root, lock):
    return _binding(root, lock["repo"], lock["workload"], lock.get("additional", {}), "tracked" in lock)


def sources(root, data):
    """Enumerate only release inputs, never arbitrary working-directory paths."""
    workload = data["workload"]
    directory = app_dir(workload)
    paths = [ROOT_TEMPLATE]
    paths += [f"{ROOT_CHART}/{f}" for f in (
        "Chart.yaml", "values.schema.json", "templates/_helpers.tpl",
        "templates/network-application.yaml", "templates/service-application.yaml",
        "templates/dev-image-applicationset.yaml",
    )]
    for name in services(data):
        paths += [f"{app_dir(name)}/values.yaml", f"{app_dir(name)}/image.yaml",
                  f"{OVERLAYS}/{name}/kustomization.yaml"]
    if data["candidate"]:
        paths.append(candidate_file(workload))
    paths += [f"{CHART}/{f}" for f in ("Chart.yaml", "values.yaml", "values.schema.json",
              "templates/_helpers.tpl", "templates/deployment.yaml", "templates/service.yaml", "templates/hpa.yaml")]
    paths += ["kubernetes-baseline/network-policies/base/kustomization.yaml",
              "kubernetes-baseline/network-policies/base/client-to-http.yaml"]
    if data["postgres"]:
        paths += [f"{directory}/migrate.yaml", "kubernetes-baseline/databases/postgres.yaml",
                  "kubernetes-baseline/databases/pg_hba.conf",
                  f"{OVERLAYS}/{workload}/postgres.yaml"]
    return paths


def load(root: Path, *, recovery=False):
    """Read the private release lock without contacting the registry."""
    path = _runtime(root) / ("recovery.json" if recovery else "release.json")
    if recovery and not path.exists() and not path.is_symlink():
        path = path.with_name("bare.json")
    try:
        data = json.loads(_read(path))
        if os.name == "posix" and stat.S_IMODE(path.stat().st_mode) != 0o600:
            raise ValueError
        if (not isinstance(data, dict) or not isinstance(data.get("postgres"), bool)
                or data != rebind(root, data)):
            raise ValueError
        return data
    except (OSError, ValueError, TypeError, KeyError, RecursionError):
        raise SystemExit("Missing or invalid private release.json. Check the reviewed revision and run make release-ready.") from None


def prepare(root: Path, repo: str, workload="hello-world", extras=(), track=False):
    """Check anonymous access before exclusively creating the private release lock."""
    data = _binding(root, repo, workload, extras, track)
    path = _runtime(root) / "release.json"
    if (path.parent / "recovery.json").exists() and load(root, recovery=True) != data:
        raise SystemExit("This checkout is recovering a different deployment.")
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
        for ref in {data["image"], data["candidate"], data.get("tracked"), *data.get("additional", {}).values()}:
            if ref and ref.startswith("ghcr.io/"):
                package, digest = ref.removeprefix("ghcr.io/").split("@")
                _verify_image(package, digest)
    except (OSError, ValueError, KeyError, TypeError, RecursionError, http.client.HTTPException):
        raise SystemExit("Cannot verify the public GHCR manifest. Check visibility, digest and Linux amd64 support.") from None

    if rebind(root, data) != data:
        raise SystemExit("HEAD changed during release verification. Review the new commit and retry.")
    return save(root, data)


def save(root, data, *, recovery=False):
    path = _runtime(root) / ("recovery.json" if recovery else "release.json")
    try:
        with os.fdopen(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w") as stream:
            json.dump(data, stream, indent=2)
            stream.write("\n")
    except FileExistsError:
        if load(root, recovery=recovery) != data:
            raise SystemExit("This run is already bound to a different release.")
    except OSError:
        raise SystemExit("Could not create the private release lock.") from None
    return data


def remember_bare_cluster(root, data):
    """Keep status and teardown available without locking an empty cluster to a service."""
    directory = _runtime(root)
    for name in ("release.json", "recovery.json"):
        path = directory / name
        if path.exists() or path.is_symlink():
            if load(root, recovery=name == "recovery.json") != data:
                raise SystemExit("Check the service selection against the existing release.")
            return
    with tempfile.NamedTemporaryFile(mode="w", dir=directory, delete=False) as stream:
        json.dump(data, stream, indent=2)
        stream.write("\n")
    os.replace(stream.name, directory / "bare.json")


def guarded_patch(app, expected, path, value):
    """Reject a stale release, different owner, project or cluster in the same API call."""
    return [
        {"op": "test", "path": "/metadata/labels/app.kubernetes.io~1managed-by", "value": "kdp-bootstrap"},
        {"op": "test", "path": "/spec/project", "value": app["spec"]["project"]},
        {"op": "test", "path": "/spec/destination", "value": app["spec"]["destination"]},
        {"op": "test", "path": "/spec/source", "value": expected},
        {"op": "replace", "path": path, "value": value},
    ]


def root_application(lock, phase):
    """Render the bootstrap input from the verified repository and checked-out Git commit."""
    if phase not in ("network", "a", "b") or (phase == "b" and not lock["candidate"]):
        raise SystemExit("The selected phase is unavailable in this release.")
    values = {"primary": lock["workload"], "phase": phase, "repository": lock["repo"],
              "revision": lock["revision"], "additional": services(lock)[1:]}
    if "tracked" in lock:
        values["imageRepository"] = lock["image"].split("@")[0]
    template = Template(_read(Path(__file__).resolve().parents[1] / ROOT_TEMPLATE).decode())
    parent = yaml.safe_load(template.substitute(GITOPS_REPO=lock["repo"], GIT_COMMIT=lock["revision"]))
    parent["spec"]["source"]["helm"] = {"valuesObject": values}
    return parent


def root_source(lock, phase):
    return root_application(lock, phase)["spec"]["source"]


@lru_cache(maxsize=8)
def _render(values):
    chart = Path(__file__).resolve().parents[1] / ROOT_CHART
    result = subprocess.run(["helm", "template", "kdp-root", str(chart), "-n", "argocd", "-f", "-"],
                            input=values, text=True, stdout=subprocess.PIPE, check=True)
    return list(yaml.safe_load_all(result.stdout))


def children(source):
    return _render(json.dumps(source["helm"]["valuesObject"]))


def expected_sources(parent, actual):
    """Only the image digest may vary for a generated Application."""
    expected = {"kdp-root": parent}
    for child in children(parent):
        if child["kind"] == "ApplicationSet":
            child = child["spec"]["template"]
            name = child["metadata"]["name"]
            if name not in actual:
                continue
            try:
                image = actual[name]["helm"]["parameters"][0]["value"]
                if not isinstance(image, str):
                    raise ValueError
            except (TypeError, KeyError, IndexError, ValueError):
                raise SystemExit("Check the generated image parameter.") from None
            ref = IMAGE.fullmatch(image)
            if not ref or ref[1] != parent["helm"]["valuesObject"]["imageRepository"]:
                raise SystemExit("Unexpected repository or digest for the generated Application.")
            child = deepcopy(child)
            child["spec"]["source"]["helm"]["parameters"][0]["value"] = image
        expected[child["metadata"]["name"]] = child["spec"]["source"]
    return expected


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

    expected = expected_sources(parent, {name: app["spec"]["source"] for name, app in apps.items()})
    if selected != "network" and lock["workload"] not in expected:
        raise SystemExit("Missing generated Application.")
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


def stage_argo(root, lock, *, check=False):
    """Verify upstream CRDs and prepare the restricted projects from the same release lock."""
    source = root.parent / "argocd"
    cache = _runtime(root) / "argo-install"
    if cache.is_symlink():
        raise SystemExit("Refusing a linked Argo CD directory.")
    pins = yaml.safe_load(_read(source / "bootstrap/upstream.yaml"))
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

    parent = root_application(lock, "network")
    cluster = yaml.safe_load(_read(source / "bootstrap/cluster.yaml"))
    objects = {"cluster.yaml": cluster, "root.yaml": parent}
    for child in children(root_source(lock, "a")):
        name = child["metadata"]["name"]
        objects[f"child-{name}.yaml"] = child
    # Limit updates to the exact ingress names rendered by these overlays.
    access = list(yaml.safe_load_all(_read(source / "rbac/app-dev-network.yaml")))
    role = next(o for o in access if o["kind"] == "Role" and o["metadata"]["name"] == "network-policy-reconciler")
    rule, = (r for r in role["rules"] if "resourceNames" in r)
    rule["resourceNames"].extend(name + "-client-to-http" for name in services(lock)[1:])
    files["app-dev-network.yaml"] = yaml.safe_dump_all(access, sort_keys=False).encode()
    for name in ("platform-root.yaml", "platform-network.yaml", "delivery.yaml"):
        obj = yaml.safe_load(_read(source / "projects" / name))
        obj["spec"]["sourceRepos"] = [lock["repo"]]
        objects[name] = obj
    if "tracked" in lock:
        objects["platform-root.yaml"]["spec"]["namespaceResourceWhitelist"].append(
            {"group": "argoproj.io", "kind": "ApplicationSet"})
    if lock["postgres"]:
        objects["platform-network.yaml"]["spec"]["destinations"].append(
            {"server": "https://kubernetes.default.svc", "namespace": "data-dev"}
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
    if {p.name for p in cache.glob("child-*.yaml")} - files.keys():
        raise SystemExit("Unexpected child manifests. Inspect the release directory.")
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


def preview(root, lock):
    """Check rendered releases against namespace quota before any provisioning."""
    base = root.parent / "kubernetes-baseline"
    quota = yaml.safe_load((base / "namespaces/base/quota.yaml").read_text())["spec"]["hard"]
    capacity = [int(quota["pods"]), 1000 * int(quota["requests.cpu"]), 1024 * int(quota["requests.memory"][:-2])]
    totals = [0, 0, 0]
    for name in services(lock):
        directory = root.parent / app_dir(name)
        cmd = ["helm", "template", name, CHART, "-n", "app-dev",
               "-f", str(directory / "values.yaml"), "-f", str(directory / "image.yaml")]
        peak = [0, 0, 0]
        for phase in ("a", "b"):
            if phase == "b":
                if name != lock["workload"] or not lock["candidate"]:
                    continue
                cmd.extend(["-f", str(root.parent / candidate_file(name))])
            rendered = subprocess.check_output(cmd, text=True)
            objects = {obj["kind"]: obj["spec"] for obj in yaml.safe_load_all(rendered)}
            spec = objects["Deployment"]
            # Allow a complete previous ReplicaSet to drain alongside one surge.
            count = 2 * objects["HorizontalPodAutoscaler"]["maxReplicas"] + spec["strategy"]["rollingUpdate"]["maxSurge"]
            pod, = spec["template"]["spec"]["containers"]
            req = pod["resources"]["requests"]
            cpu, memory = int(req["cpu"][:-1]), int(req["memory"][:-2])
            # General-purpose Autopilot bursting minimums and CPU:RAM ratio.
            cpu = max(cpu, 50, math.ceil(memory * 1000 / (1024 * 6.5)))
            memory = max(memory, 52, math.ceil(cpu * 1024 / 1000))
            for i, amount in enumerate((count, count * cpu, count * memory)):
                peak[i] = max(peak[i], amount)
            if phase == "a":
                print(rendered, end="")
        probe = directory / "probe/pod.yaml"
        client = yaml.safe_load((probe if probe.is_file() else base / "checks/http-client.yaml").read_text())
        request = client["spec"]["containers"][0]["resources"]["requests"]
        for i, extra in enumerate((1, int(request["cpu"][:-1]), int(request["memory"][:-2]))):
            totals[i] += peak[i] + extra
        policies = subprocess.check_output(["kubectl", "kustomize", f"{OVERLAYS}/{name}"], text=True)
        for policy in yaml.safe_load_all(policies):
            if name != lock["workload"]:
                policy["metadata"]["name"] = name + "-" + policy["metadata"]["name"]
            print("---")
            print(yaml.safe_dump(policy, sort_keys=False), end="")
    if any(used > limit for used, limit in zip(totals, capacity)):
        raise SystemExit("app-dev needs %d pods, %dm CPU, %dMi memory. Quota allows %d pods, %dm CPU, %dMi memory."
                         % (*totals, *capacity))


if __name__ == "__main__":
    os.umask(0o077)
    root = Path(__file__).resolve().parents[1] / "infra"
    workload = os.environ.get("WORKLOAD", "hello-world")
    extras = os.environ["EXTRA_APPS"].split(",") if os.getenv("EXTRA_APPS") else ()
    track = os.getenv("TRACK_DEV", "false")
    repo = os.environ.get("GITOPS_REPO", DEFAULT_REPO)
    if track not in ("true", "false"):
        sys.exit("TRACK_DEV must be true or false.")
    if sys.argv[1:] in (["--preview"], ["--tree"]):
        data = _binding(root, repo, workload, extras, track == "true")
        if sys.argv[1] == "--tree":
            print(yaml.safe_dump_all(children(root_source(data, "a")), sort_keys=False), end="")
        else:
            preview(root, data)
        sys.exit()
    restoring = len(sys.argv) == 3 and sys.argv[1] in ("--restore", "--restore-bare")
    sync = len(sys.argv) == 3 and sys.argv[1] == "--verify-sync" and sys.argv[2] in ("current", "a", "b")
    if not sync and not restoring and sys.argv[1:] not in ([], ["--check"], ["--describe"]):
        sys.exit("Usage: release.py [--check | --verify-sync current|a|b]")
    check = bool(sys.argv[1:])
    changed = subprocess.run(
        ["git", "status", "--porcelain", "--untracked-files=all", "--",
         "infra", "applications", "helm", "argocd", "kubernetes-baseline", "examples/release-a-b"],
        cwd=root.parent, stdout=subprocess.PIPE,
    )
    if changed.returncode or changed.stdout:
        sys.exit("Use infrastructure, charts and application files from the reviewed public commit. Check git status.")
    # Recovery needs no registry, GitHub or chart download. Never authorize a deployment with this record.
    if restoring or sys.argv[1:] == ["--describe"]:
        data = _binding(root, repo, workload, extras, track == "true")
        fingerprint = sha256((json.dumps(data, indent=2) + "\n").encode()).hexdigest()
        if (_runtime(root) / "release.json").exists() and load(root) != data:
            sys.exit("Check the service selection against the existing release.")
        if restoring:
            if fingerprint != sys.argv[2]:
                sys.exit("The candidate changed during recovery.")
            if sys.argv[1] == "--restore-bare":
                remember_bare_cluster(root, data)
            else:
                save(root, data, recovery=True)
        else:
            print(workload, "postgres" if data["postgres"] else "stateless", ",".join(extras) or "-", fingerprint)
        sys.exit()
    if sys.argv[1:] == ["--check"] and not (_runtime(root) / "release.json").exists():
        lock = load(root, recovery=True)
        print(lock["workload"], "postgres" if lock["postgres"] else "stateless", ",".join(services(lock)[1:]))
        sys.exit()
    lock = load(root) if check else prepare(root, repo, workload, extras, track == "true")
    try:
        stage_argo(root, lock, check=check)
    except (OSError, ValueError, KeyError, yaml.YAMLError, http.client.HTTPException):
        raise SystemExit("Check the private Argo CD inputs and access to the upstream release.") from None
    workload = lock["workload"]
    if sync:
        try:
            selected = verify_sync(lock, sys.argv[2], json.load(sys.stdin)["items"])
        except (KeyError, ValueError, TypeError, IndexError, AttributeError):
            sys.exit("Missing or incomplete Argo CD Application status.")
        print(f"Verified kdp-root and its children at {lock['revision']} (release {selected}).")
    elif check:
        print(workload, "postgres" if lock["postgres"] else "stateless", ",".join(services(lock)[1:]))
    else:
        print("Verified", lock["repo"], lock["revision"], workload, lock["image"])
