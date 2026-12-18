"""Initialize Terraform roots and verify private inputs before manual operations."""

import argparse
import json
import os
from pathlib import Path
import re
import subprocess
import sys

from .gke_target import verify_target
from .identity import private_dir, verify_identity

LAYERS = ("foundation", "cluster", "cloud-run")
PRIVATE = private_dir()


def output(path, key):
    return subprocess.check_output(
        ["terraform", "output", "-raw", key], cwd=path, text=True
    ).strip()


def backend_config(path):
    # Inspect only Terraform's backend metadata, never print its contents.
    backend = json.loads((path / ".terraform/terraform.tfstate").read_text())["backend"]
    config = backend["config"]
    if backend["type"] != "gcs" or not re.fullmatch(r"tfstate-dev-[a-f0-9]{24}", config.get("bucket") or ""):
        raise SystemExit("Expected the dev GCS backend.")
    if any(config.get(key) for key in (
        "credentials", "access_token", "impersonate_service_account", "storage_custom_endpoint",
        "encryption_key", "kms_encryption_key",
    )):
        raise SystemExit("Unexpected GCS backend override.")
    return config


def check_backend(path, bucket, prefix):
    config = backend_config(path)
    if (config["bucket"], config["prefix"]) != (bucket, prefix):
        raise SystemExit("Unexpected backend for " + prefix)
    if subprocess.check_output(["terraform", "workspace", "show"], cwd=path, text=True).strip() != "default":
        raise SystemExit("Expected the default workspace in " + prefix)


def check_environment(private, *, require_adc=True):
    # Keep the documented ADC and kubeconfig paths. Reject alternate identities,
    # endpoint redirects and Terraform debug logs before reading private state.
    prefixes = (
        "TF_CLI_ARGS", "TF_VAR_", "TF_LOG", "KUBE_", "GOOGLE_BACKEND_", "CLOUDSDK_AUTH_",
        "CLOUDSDK_API_ENDPOINT_OVERRIDES_", "TF_REATTACH_PROVIDERS",
    )
    overrides = {
        "STORAGE_EMULATOR_HOST", "GOOGLE_ENCRYPTION_KEY", "GOOGLE_KMS_ENCRYPTION_KEY",
        "CLOUDSDK_CORE_LOG_HTTP", "CLOUDSDK_CORE_ACCOUNT", "CLOUDSDK_ACTIVE_CONFIG_NAME",
        "CLOUDSDK_CORE_CUSTOM_CA_CERTS_FILE", "CLOUDSDK_BILLING_QUOTA_PROJECT",
        "GOOGLE_CLOUD_QUOTA_PROJECT", "SSLKEYLOGFILE", "TF_CLI_CONFIG_FILE",
        "TF_WORKSPACE", "TF_DATA_DIR", "GOOGLE_CREDENTIALS", "GOOGLE_OAUTH_ACCESS_TOKEN",
        "GOOGLE_CLOUD_KEYFILE_JSON", "GCLOUD_KEYFILE_JSON", "GOOGLE_IMPERSONATE_SERVICE_ACCOUNT",
    }
    if any(
        key.startswith(prefixes) or key in overrides
        or (key.startswith("GOOGLE_") and key.endswith("_CUSTOM_ENDPOINT"))
        for key in os.environ
    ):
        raise SystemExit("Use a clean shell without Terraform, Google or Kubernetes overrides.")

    # Fail before reading state if this shell would fall back to another profile.
    config = private / "gcloud"
    adc = config / "application_default_credentials.json"
    if (
        os.environ.get("CLOUDSDK_CONFIG") != str(config)
        or os.environ.get("GOOGLE_APPLICATION_CREDENTIALS") != str(adc)
        or os.environ.get("KUBECONFIG", str(private / "kubeconfig")) != str(private / "kubeconfig")
        or config.resolve() != config
        or adc.is_symlink()
        or (require_adc and (not adc.is_file() or adc.stat().st_size == 0))
    ):
        raise SystemExit("Restore the private gcloud configuration and ADC from the dev guide.")

    if not require_adc and not adc.exists():
        return
    try:
        credentials = json.loads(adc.read_text())
        if not isinstance(credentials, dict) or credentials.get("type") != "authorized_user":
            raise ValueError
    except (OSError, ValueError):
        raise SystemExit("Use the dedicated user ADC created by the dev login.") from None


def check_sources(root, backend):
    """Require the index and the raw Terraform inputs on disk to match HEAD."""
    def git(*args):
        return subprocess.check_output(["git", "--no-replace-objects", *args], cwd=root.parent)

    suffixes = (".tf", ".tf.json", ".hcl", ".tftest.json", ".tf.example", ".tfvars.example")
    revision = git("rev-parse", "--verify", "HEAD^{commit}").decode().strip()
    staged = git("diff", "--cached", "--no-renames", "--name-only", "-z", revision, "--", "infra")
    if any(os.fsdecode(name).endswith(suffixes) for name in staged.split(b"\0")):
        raise SystemExit("Commit or restore staged Terraform inputs before deployment.")

    expected = {}
    for entry in git("ls-tree", "-r", "-z", revision, "--", "infra").split(b"\0"):
        if entry:
            metadata, name = entry.split(b"\t", 1)
            if os.fsdecode(name).endswith(suffixes):
                expected[os.fsdecode(name)] = metadata.split()[2]

    found = set()
    for directory, dirs, files in os.walk(root):
        path = Path(directory)
        if any((path / child).is_symlink() for child in dirs):
            raise SystemExit("Refusing linked Terraform source directories.")
        if ".terraform" in dirs:
            dirs.remove(".terraform")
        for name in files:
            file = path / name
            if file == backend or not name.endswith(suffixes):
                continue
            if file.is_symlink() or not file.is_file() or name.endswith(("override.tf", ".tf.json")):
                raise SystemExit("Review unexpected Terraform configuration in " + path.name)
            found.add(file.relative_to(root.parent).as_posix())
    if not expected or found != expected.keys():
        raise SystemExit("Review missing or unexpected Terraform files against HEAD.")
    # Git diff alone can miss skip-worktree entries and changes hidden by clean filters.
    if git("hash-object", "--no-filters", "--", *expected).splitlines() != list(expected.values()):
        raise SystemExit("Commit or restore Terraform edits before deployment.")


def check_checkout(root):
    """Keep Terraform data ignored and detect inputs that were force-added."""
    if any(k in os.environ for k in ("GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE")):
        raise SystemExit("Use the checkout's default Git directory and index.")
    bootstrap = root / "bootstrap/dev"
    backend = bootstrap / "backend.gcs.tf"
    files = [backend, bootstrap / "terraform.tfvars", root / "live/dev/cluster/terraform.tfvars",
             root / "live/dev/cloud-run/terraform.tfvars"]
    for layer in ("bootstrap", *LAYERS):
        path = bootstrap if layer == "bootstrap" else root / "live/dev" / layer
        if not path.is_dir() or path.resolve() != path:
            raise SystemExit("Expected an unlinked Terraform root for " + layer)
        files.extend(path / name for name in (
            ".terraform/terraform.tfstate", "terraform.tfstate", "terraform.tfstate.backup", "errored.tfstate",
            f"{layer}.tfplan", "retire.tfplan", "upstream.auto.tfvars.json",
        ))
        if layer == "cloud-run":
            files.extend(path / f"{phase}.tfplan" for phase in (
                "stable", "stage", "canary", "half", "promote", "rollback",
            ))
    if any(file.resolve() != file for file in files):
        raise SystemExit("Refusing linked Terraform inputs, plans or state.")
    names = [p.relative_to(root.parent).as_posix() for p in files]
    ignored = subprocess.run(
        ["git", "check-ignore", "--", *names], cwd=root.parent, text=True, stdout=subprocess.PIPE
    )
    if ignored.returncode or set(ignored.stdout.splitlines()) != set(names):
        raise SystemExit("Private Terraform paths must be untracked and ignored. Check git status and .gitignore.")
    if not (bootstrap / "terraform.tfvars").is_file():
        raise SystemExit("Copy terraform.tfvars.example to terraform.tfvars in infra/bootstrap/dev.")
    template = bootstrap / "backend.tf.example"
    if template.is_symlink() or (backend.exists() and backend.read_bytes() != template.read_bytes()):
        raise SystemExit("Expected backend.gcs.tf to match backend.tf.example. Check state before proceeding.")

    check_sources(root, backend)


def preflight(root):
    """Check before bootstrap too. No Terraform workspace or state is required."""
    check_environment(PRIVATE)
    bootstrap = root / "bootstrap/dev"
    check_inputs(bootstrap, "terraform.tfvars")
    if (bootstrap / ".terraform/terraform.tfstate").exists():
        config = backend_config(bootstrap)
        if config.get("prefix") != "dev/bootstrap":
            raise SystemExit("Expected the dev bootstrap prefix.")
    return verify_identity()


def check_inputs(path, allowed="upstream.auto.tfvars.json"):
    """Allow local overrides only in roots with documented configuration options."""
    names = {allowed}
    if path.name in ("cluster", "cloud-run"):
        names.add("terraform.tfvars")
    for pattern in ("terraform.tfvars", "terraform.tfvars.json", "*.auto.tfvars", "*.auto.tfvars.json"):
        for file in path.glob(pattern):
            if file.is_symlink() or file.name not in names:
                raise SystemExit("Unexpected automatic variable file in " + path.name)


def cluster_settings(path):
    return _settings(path, ("mode", "region", "zone", "machine_type", "node_count"))


def _settings(path, keys, *flags):
    """Ask Terraform to resolve defaults and local overrides without printing them."""
    expression = "jsonencode({ " + ", ".join(f"{key} = var.{key}" for key in keys) + " })"
    encoded = subprocess.check_output(
        ["terraform", "console", "-no-color", *flags], input=expression + "\n", cwd=path, text=True,
        stderr=subprocess.DEVNULL, timeout=60,
    )
    # The console prints the JSON string in quotes.
    settings = json.loads(json.loads(encoded))
    if not isinstance(settings, dict) or set(settings) != set(keys):
        raise SystemExit("Check the current settings before applying the saved plan.")
    return settings


def inputs(root, layer, project, bucket):
    # Cloud Run and the GKE foundation each depend only on shared bootstrap.
    values = {"project_id": project}
    if layer == "cluster":
        previous = root / "live/dev/foundation"
        check_backend(previous, bucket, "dev/foundation")
        values["node_service_account"] = output(previous, "node_service_account")
    return values


def platform_target(root, project, bucket):
    """Resolve kubectl directly from the reviewed cluster and the live DNS endpoint."""
    previous = root / "live/dev/cluster"
    check_backend(previous, bucket, "dev/cluster")
    location = output(previous, "location")
    kubeconfig = str(PRIVATE / "kubeconfig")
    server = verify_target(kubeconfig, project, location, output(previous, "cluster_name"), previous)
    return {"project_id": project, "location": location, "kubeconfig_path": kubeconfig, "cluster_server": server}


def initialize(root, layer, project, bucket):
    path = root / "live/dev" / layer
    check_inputs(path)
    values = inputs(root, layer, project, bucket)
    generated = path / "upstream.auto.tfvars.json"
    if generated.exists() and json.loads(generated.read_text()) != values:
        raise SystemExit("Upstream values changed. Inspect the existing state and inputs before reinitializing.")
    subprocess.run(["terraform", "init", "-input=false", "-lockfile=readonly",
                    "-backend-config=bucket=" + bucket], cwd=path, check=True)
    check_backend(path, bucket, "dev/" + layer)
    if not generated.exists():
        with generated.open("x") as stream:
            json.dump(values, stream, indent=2)
            stream.write("\n")
    print("Ready for a manual plan in", path)


# Verify actual traffic independently of a plan's filename and phase variable.
RUN_PHASES = {"stable": 0, "stage": 0, "canary": 10, "half": 50, "promote": 100, "rollback": 0}


def check_traffic(routes, phase, stable, candidate):
    target = "TRAFFIC_TARGET_ALLOCATION_TYPE_"
    expected = [(target + "LATEST", "", 100)]
    if phase != "stable":
        weight = RUN_PHASES[phase]
        expected = [(target + "REVISION", revision, percent)
                    for revision, percent in ((stable, 100 - weight), (candidate, weight)) if percent]
    actual = [(r.get("type"), r.get("revision") or "", r.get("percent")) for r in routes]
    if (any(r.get("tag") for r in routes) or len(actual) != len(expected) or set(actual) != set(expected)):
        raise SystemExit("Planned Cloud Run traffic does not match the approved phase and revisions.")


def check_run_plan(path, saved, project, plan, revisions, retire_phase):
    """Bind rollout approval to the selected service, images and named revisions."""
    retire = plan == "retire.tfplan"
    phase = retire_phase if retire else plan.removesuffix(".tfplan")
    if phase not in RUN_PHASES or len(revisions) != {"stable": 0, "stage": 1}.get(phase, 2):
        raise SystemExit("Check the phase and pass the recorded revision names in order.")
    keys = ("service_name", "region", "account_id", "stable_image", "candidate_image")
    expected = _settings(path, keys, "-var=phase=stable", "-var=stable_revision=", "-var=candidate_revision=")
    stable, candidate = (*revisions, "", "")[:2]
    expected.update(phase=phase, stable_revision=stable, candidate_revision=candidate)
    if any(saved["variables"][key]["value"] != value for key, value in expected.items()):
        raise SystemExit("Cloud Run inputs or revisions differ from the saved plan. Review and re-plan.")

    service = "module.service.google_cloud_run_v2_service.this"
    targets = {
        "google_project_service.run": {"service": "run.googleapis.com"},
        "module.service.google_service_account.runtime": {"account_id": expected["account_id"]},
        service: {"name": expected["service_name"], "location": expected["region"]},
    }
    allowed = "delete" if retire else "create" if phase == "stable" else "update"
    changed = False
    for item in saved.get("resource_changes", []):
        address, change = item["address"], item["change"]
        if address not in targets:
            raise SystemExit("Unexpected resource in the Cloud Run plan.")
        action = change["actions"]
        if action != ["no-op"] or retire:
            if action != [allowed] or (allowed == "update" and address != service):
                raise SystemExit("Unexpected Cloud Run action. Check the phase and review replacements.")
            changed = True
        values = change["before" if retire else "after"]
        if values["project"] != project or any(values[k] != v for k, v in targets[address].items()):
            raise SystemExit("Unexpected project or Cloud Run resource target.")
        if address == service and not retire:
            image = expected["stable_image" if phase == "stable" else "candidate_image"]
            if values["template"][0]["containers"][0]["image"] != image:
                raise SystemExit("Unexpected Cloud Run revision image.")
            check_traffic(values.get("traffic") or [], phase, stable, candidate)
    if not changed:
        raise SystemExit("No Cloud Run changes to apply. Inspect the current service and traffic.")


def check_layer(root, layer, project, bucket, plan=None, revisions=(), retire_phase=None, *, network_only=False):
    """Recheck the generated inputs and their sources before using a saved plan."""
    path = root / "live/dev" / layer
    check_inputs(path)
    check_backend(path, bucket, "dev/" + layer)
    expected = inputs(root, layer, project, bucket)
    if json.loads((path / "upstream.auto.tfvars.json").read_text()) != expected:
        raise SystemExit("Review the private inputs in " + layer)
    if network_only:
        if layer != "cluster" or plan not in (None, "retire.tfplan"):
            raise SystemExit("Network recovery is restricted to cluster retirement.")
        check_recovery_target(project, bucket)
    if plan:
        # Saved plans embed their own provider inputs. Never print or persist plan JSON.
        if (path / plan).is_symlink() or not (path / plan).is_file():
            raise SystemExit(f"Expected the reviewed plan in the {layer} root.")
        saved = json.loads(subprocess.check_output(
            ["terraform", "show", "-json", plan], cwd=path, text=True, stderr=subprocess.DEVNULL
        ))
        if layer == "cluster":
            expected = expected | cluster_settings(path)
        if any(saved["variables"][key]["value"] != value for key, value in expected.items()):
            raise SystemExit(f"The saved plan targets a different {layer}. Review and re-plan.")
        if layer == "cloud-run":
            return check_run_plan(path, saved, project, plan, revisions, retire_phase)
        changes = saved.get("resource_changes", [])
        if layer == "foundation":
            if any("delete" in item["change"]["actions"] for item in changes):
                raise SystemExit("Foundation removal requires a separate review.")
            return
        if plan == "retire.tfplan":
            location = check_cluster_deletions(changes, expected, network_only)
            if not network_only:
                check_platform_retired(root, project, bucket, location)
        elif any("delete" in item["change"]["actions"] for item in changes):
            raise SystemExit("Refusing replacement. Retire the existing dev cluster first.")


def check_legacy_state(bucket):
    """A previous Terraform release may still own the Kubernetes namespaces."""
    prefix = f"gs://{bucket}/dev/"
    try:
        listing = subprocess.check_output(
            ["gcloud", "storage", "ls", prefix], text=True, stderr=subprocess.DEVNULL, timeout=30
        )
        entries = {line.rstrip("/") for line in listing.splitlines() if line}
        if not {prefix + "bootstrap", prefix + "cluster"} <= entries:
            raise ValueError
        if prefix + "platform" not in entries:
            return
        # Never log state or treat an inaccessible legacy prefix as empty.
        legacy = json.loads(subprocess.check_output(
            ["gcloud", "storage", "cat", prefix + "platform/default.tfstate"],
            text=True, stderr=subprocess.DEVNULL, timeout=60
        ))
        if not legacy.get("lineage") or legacy.get("resources") != []:
            raise ValueError
    except (OSError, ValueError, AttributeError, subprocess.SubprocessError):
        raise SystemExit("Check dev/platform state. Retire legacy namespaces on the original revision first.") from None


def check_recovery_target(project, bucket):
    """Without Kubernetes, require explicit proof that both GKE and disks are absent."""
    check_legacy_state(bucket)
    for kind in ("container clusters", "compute disks"):
        result = subprocess.run(
            ["gcloud", *kind.split(), "list", "--project=" + project, "--format=json"],
            capture_output=True, text=True, timeout=60, check=True,
        )
        # Partial inventories can exit successfully with a warning.
        if result.stderr.strip() or json.loads(result.stdout) != []:
            raise SystemExit("Recovery requires a clean inventory. Inspect " + kind + " in the dev project.")


def check_cluster_deletions(changes, settings, network_only):
    """A plan's input variables alone say nothing about the objects already in state."""
    project = settings["project_id"]
    autopilot = settings["mode"] == "autopilot"
    location = settings["region"] if autopilot else settings["zone"]
    region = location if autopilot else location.rsplit("-", 1)[0]
    regional = f"projects/{project}/regions/{region}"
    # Match the provider's prior IDs as well as the Terraform addresses and attributes.
    targets = {
        "module.network.google_compute_network.cluster": dict(
            name="kdp-dev-vpc", id=f"projects/{project}/global/networks/kdp-dev-vpc"),
        "module.network.google_compute_subnetwork.cluster": dict(
            name="kdp-dev-nodes", region=region, id=f"{regional}/subnetworks/kdp-dev-nodes"),
        "module.network.google_compute_router.cluster": dict(
            name="kdp-dev-router", region=region, id=f"{regional}/routers/kdp-dev-router"),
        "module.network.google_compute_router_nat.outbound": dict(
            name="kdp-dev-nat", region=region, router="kdp-dev-router", id=f"{project}/{region}/kdp-dev-router/kdp-dev-nat"),
    }
    cluster = "module.gke.google_container_cluster.this"
    if not network_only:
        targets[cluster] = dict(name="kdp-dev", location=location, enable_autopilot=autopilot,
                                id=f"projects/{project}/locations/{location}/clusters/kdp-dev")
        if not autopilot:
            targets["module.gke.google_container_node_pool.workers[0]"] = dict(
                name="workers", location=location, cluster="kdp-dev", id=f"{project}/{location}/kdp-dev/workers")
    for item in changes:
        address, change = item.get("address"), item["change"]
        if (address == "module.gke.data.google_container_engine_versions.zone[0]" and not autopilot
                and item.get("mode") == "data" and change["actions"] == ["no-op"]):
            continue
        before = change.get("before") or {}
        target = targets.pop(address, None)
        if (change["actions"] != ["delete"] or not target or item.get("deposed") or item.get("previous_address")
                or before.get("project") != project or any(before.get(k) != v for k, v in target.items())):
            raise SystemExit(f"Unexpected destroy action or prior identity for {address}. Review the cluster plan.")
    if cluster in targets:
        raise SystemExit("A full retirement must include the verified dev cluster.")
    return location


def check_dedicated_cluster(kube):
    """Stop before removing workloads from a cluster that another team is using."""
    from .retire import INVENTORY

    # GKE manages these system namespaces. Review new add-ons before expanding this list.
    system = {"kube-system", "gke-gmp-system", "gmp-system", "gmp-public", "gke-managed-cim",
              "gke-managed-system", "gke-managed-metrics-server", "gke-managed-volumepopulator",
              "gke-managed-filestorecsi", "gke-managed-networking-dra-driver"}
    # Namespace and application ownership checks cover app-dev and data-dev separately.
    items = json.loads(kube("get", INVENTORY, "--all-namespaces", "-o", "json"))["items"]
    controllers = {"argocd-application-controller": "StatefulSet", "argocd-applicationset-controller": "Deployment",
                   "argocd-server": "Deployment", "argocd-repo-server": "Deployment", "argocd-redis": "Deployment",
                   "argocd-redis-secret-init": "Job"}
    if not isinstance(items, list):
        raise SystemExit("Expected a complete cluster workload inventory.")
    owners = {obj["metadata"]["uid"]: obj for obj in items if obj["metadata"]["namespace"] == "argocd"}
    for obj in items:
        kind, meta = obj["kind"], obj["metadata"]
        ns, name = meta["namespace"], meta["name"]
        if ns in system or ns in ("app-dev", "data-dev") or (ns, kind, name) == ("default", "Service", "kubernetes"):
            continue
        labels = meta.get("labels", {})
        component = labels.get("app.kubernetes.io/name")
        if (ns == "argocd" and labels.get("app.kubernetes.io/instance") == "argocd"
                and labels.get("app.kubernetes.io/managed-by") == "Helm" and component in controllers):
            if name == component and (kind == controllers[name] or (kind == "Service" and controllers[name] != "Job")):
                continue
            # A Pod or ReplicaSet must belong to the corresponding chart controller.
            parents = [owners.get(ref["uid"]) for ref in meta.get("ownerReferences", []) if ref.get("controller")]
            if len(parents) == 1 and parents[0]:
                parent = parents[0]
                allowed = {"ReplicaSet": ("Deployment",), "Pod": ("ReplicaSet", "StatefulSet", "Job")}
                if (parent["kind"] in allowed.get(kind, ())
                        and parent["metadata"].get("labels", {}).get("app.kubernetes.io/name") == component):
                    continue
        raise SystemExit(f"Review unrelated workload {ns}/{kind}/{name} before retiring this dedicated cluster.")


def check_platform_retired(root, project, bucket, location):
    """A cluster destroy must never strand workloads or a bound disk."""
    from .cluster_client import Client
    from .retire import assert_retired

    check_legacy_state(bucket)
    target = platform_target(root, project, bucket)
    if target["location"] != location:
        raise SystemExit("The live cluster and the destroy plan target different locations.")
    kube = Client(target)
    if kube("get", "namespace", "app-dev", "data-dev", "--ignore-not-found", "-o", "name").strip():
        raise SystemExit("Workload namespaces still exist. Run make dev-down before cluster deletion.")
    assert_retired(kube)
    if kube("get", "pv", "-o", "name").strip():
        raise SystemExit("Review remaining volumes before deleting the cluster.")
    check_dedicated_cluster(kube)


def verified_project(root):
    check_checkout(root)
    account = preflight(root)
    bootstrap = root / "bootstrap/dev"
    project = output(bootstrap, "project_id")
    bucket = output(bootstrap, "state_bucket")
    if (not re.fullmatch(r"[a-z][a-z0-9-]{4,28}[a-z0-9]", project)
            or not re.fullmatch(r"tfstate-dev-[a-f0-9]{24}", bucket)):
        raise SystemExit("Unexpected bootstrap outputs.")
    check_backend(bootstrap, bucket, "dev/bootstrap")
    return account, project, bucket


def main():
    os.umask(0o077)
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("preflight", "init"))
    parser.add_argument("layer", nargs="?", choices=(*LAYERS, "platform"))
    parser.add_argument("--plan", help="Recheck a saved plan before applying.")
    parser.add_argument("--revisions", nargs="+", default=(), help="Recorded Cloud Run revisions, A then B.")
    parser.add_argument("--retire-phase", choices=RUN_PHASES, help="Last Cloud Run phase before retirement.")
    parser.add_argument("--retired", action="store_true", help="Require no workloads before namespace removal.")
    parser.add_argument("--dedicated", action="store_true", help="Check for unrelated workloads before retirement.")
    parser.add_argument("--network-only", action="store_true", help="Recover after verified GKE deletion.")
    args = parser.parse_args()
    if args.network_only and (args.action != "preflight" or args.layer != "cluster"):
        parser.error("--network-only requires preflight cluster.")
    if (args.retired or args.dedicated) and (args.action != "preflight" or args.layer != "platform"):
        parser.error("--retired and --dedicated require preflight platform.")
    if args.plan is not None:
        names = RUN_PHASES if args.layer == "cloud-run" else (args.layer,)
        allowed = {name + ".tfplan" for name in names if name}
        if args.layer in ("cluster", "cloud-run"):
            allowed.add("retire.tfplan")
        if args.action != "preflight" or args.layer not in LAYERS or args.plan not in allowed:
            parser.error("--plan requires preflight and a matching foundation, cluster or Cloud Run plan.")
    if args.revisions and (args.layer != "cloud-run" or not args.plan):
        parser.error("--revisions requires a Cloud Run plan.")
    if bool(args.retire_phase) != (args.layer == "cloud-run" and args.plan == "retire.tfplan"):
        parser.error("--retire-phase is required only for a Cloud Run retirement plan.")
    if args.action == "init" and not args.layer:
        parser.error("init requires a layer.")
    root = Path(__file__).resolve().parents[1] / "infra"
    if not args.layer:
        check_checkout(root)
        print("Verified gcloud and ADC user:", preflight(root))
        return
    account, project, bucket = verified_project(root)
    if args.layer == "platform":
        target = platform_target(root, project, bucket)
        if args.action == "init":
            check_legacy_state(bucket)
        if args.dedicated or args.retired:
            from .cluster_client import Client
            from .retire import assert_retired
            kube = Client(target)
            if args.dedicated:
                check_dedicated_cluster(kube)
            if args.retired:
                assert_retired(kube)
    elif args.action == "init":
        initialize(root, args.layer, project, bucket)
    else:
        check_layer(root, args.layer, project, bucket, args.plan, args.revisions, args.retire_phase,
                    network_only=args.network_only)
    print("Verified user, project and layer:", account, project, args.layer)


if __name__ == "__main__":
    try:
        main()
    except (OSError, subprocess.SubprocessError, ValueError, KeyError):
        sys.exit("Stopped. Check the current root, backend and private inputs before retrying.")
