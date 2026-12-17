"""Initialize Terraform roots and verify private inputs before manual operations."""

import argparse
import json
import os
from pathlib import Path
import re
import subprocess
import sys
from tempfile import TemporaryDirectory

from .gke_target import verify_target
from .identity import private_dir, verify_identity

LAYERS = ("foundation", "cluster", "platform", "cloud-run")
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


def check_environment(private):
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
        or not adc.is_file()
        or adc.stat().st_size == 0
    ):
        raise SystemExit("Restore the private gcloud configuration and ADC from the dev guide.")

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
    if layer == "platform":
        from scripts.release import load

        previous = root / "live/dev/cluster"
        check_backend(previous, bucket, "dev/cluster")
        values["location"] = output(previous, "location")
        values["kubeconfig_path"] = str(PRIVATE / "kubeconfig")
        values["cluster_server"] = verify_target(
            values["kubeconfig_path"], project, values["location"], output(previous, "cluster_name")
        )
        # Bind namespace creation to the reviewed release, including saved-plan checks.
        values["enable_database_namespace"] = load(root)["postgres"]
    return values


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


def check_namespace_deletions(changes, database):
    """Never approve deletion of a namespace outside the inspected installation."""
    allowed = {"app-dev", "data-dev"} if database else {"app-dev"}
    for item in changes:
        change = item["change"]
        if item["type"] != "kubernetes_namespace_v1" or "delete" not in change["actions"]:
            continue
        before = change.get("before") or {}
        metadata = before.get("metadata")
        if not isinstance(metadata, list) or len(metadata) != 1 or not isinstance(metadata[0], dict):
            raise SystemExit("Missing namespace identity in the saved plan. Stop before deletion.")
        namespace = metadata[0].get("name")
        if (namespace not in allowed or before.get("id") != namespace
                or item.get("address") != f'module.baseline["{namespace}"].kubernetes_namespace_v1.workload'):
            raise SystemExit("Unrecognized namespace deletion. Review the previous installation and its inventory.")


def check_layer(root, layer, project, bucket, plan=None, revisions=(), retire_phase=None):
    """Recheck the generated inputs and their sources before using a saved plan."""
    path = root / "live/dev" / layer
    check_inputs(path)
    check_backend(path, bucket, "dev/" + layer)
    expected = inputs(root, layer, project, bucket)
    if json.loads((path / "upstream.auto.tfvars.json").read_text()) != expected:
        raise SystemExit("Review the private inputs in " + layer)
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
        # Ordinary plans can also replace the cluster or a namespace.
        target = {"cluster": "google_container_cluster", "platform": "kubernetes_namespace_v1"}[layer]
        if plan == "retire.tfplan" or any(
            change["type"] == target and "delete" in change["change"]["actions"]
            for change in saved.get("resource_changes", [])
        ):
            if layer == "cluster":
                check_platform_retired(root, bucket)
            else:
                check_namespace_deletions(saved.get("resource_changes", []), expected.get("enable_database_namespace") is True)
                check_retirement(root)


def check_platform_retired(root, bucket):
    """Require empty platform state or evidence the platform was never initialized."""
    path = root / "live/dev/platform"
    if not path.is_dir() or path.resolve() != path:
        raise SystemExit("Expected the platform root.")
    check_inputs(path)
    if (path / ".terraform/terraform.tfstate").exists() or any(
        ".tfstate" in p.name or ".tfplan" in p.name or ".tfvars" in p.name for p in path.iterdir()
    ):
        check_backend(path, bucket, "dev/platform")
        require_empty_platform(path, bucket)
        return

    # Only an untouched root can skip the state read. Never infer absence from a failed lookup.
    prefix = f"gs://{bucket}/dev/"
    try:
        listing = subprocess.check_output(
            ["gcloud", "storage", "ls", prefix], text=True, stderr=subprocess.DEVNULL, timeout=30
        )
        entries = {line.rstrip("/") for line in listing.splitlines() if line}
        required = {prefix + "bootstrap", prefix + "cluster"}
        if required <= entries <= {prefix + layer for layer in ("bootstrap", "foundation", "cluster", "cloud-run")}:
            return
    except (OSError, ValueError, subprocess.SubprocessError):
        pass
    raise SystemExit("Cannot verify an unused platform prefix. Inspect the GCS inventory.")


def require_empty_platform(path, bucket):
    # Require existing remote state before opening it. Never treat a missing object as empty.
    try:
        subprocess.run([
            "gcloud", "storage", "objects", "describe", f"gs://{bucket}/dev/platform/default.tfstate"
        ], check=True, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=30)
        # Check even deposed instances. Keep raw state in memory and out of diagnostics.
        state = json.loads(subprocess.check_output(
            ["terraform", "state", "pull"], cwd=path, stderr=subprocess.DEVNULL, timeout=60
        ))
        if not isinstance(state, dict) or not state.get("lineage") or state.get("resources") != []:
            raise ValueError
    except (OSError, ValueError, subprocess.SubprocessError):
        raise SystemExit("Expected an existing, readable and empty platform state.") from None


def refresh_platform(root, project, bucket, previous_location=None):
    """Rebind an empty platform after a same-project rebuild."""
    path = root / "live/dev/platform"
    check_inputs(path)
    check_backend(path, bucket, "dev/platform")
    generated = path / "upstream.auto.tfvars.json"
    before = generated.read_bytes()
    old = json.loads(before)
    current = inputs(root, "platform", project, bucket)
    if not isinstance(old, dict) or not old.get("cluster_server"):
        raise SystemExit("Expected the original platform inputs.")
    # A location change needs explicit confirmation of the previous target.
    expected = {**current, "cluster_server": old["cluster_server"]}
    # Only reselect the optional namespace after confirming the old state is empty.
    if "enable_database_namespace" in current:
        if "enable_database_namespace" not in old:
            expected.pop("enable_database_namespace")
        elif isinstance(old["enable_database_namespace"], bool):
            expected["enable_database_namespace"] = old["enable_database_namespace"]
        else:
            raise SystemExit("Invalid previous namespace selection.")
    if previous_location is not None:
        if not re.fullmatch(r"[a-z]+-[a-z]+[0-9]+(?:-[a-z])?", previous_location):
            raise SystemExit("Expected a previous GKE region or zone.")
        expected["location"] = previous_location
        if "zone" in old:
            expected["zone"] = expected.pop("location")
    if old != expected:
        raise SystemExit("Check project, private kubeconfig and previous location before rebinding.")
    if old == current:
        raise SystemExit("The platform target is unchanged. Use init platform.")
    require_empty_platform(path, bucket)

    with TemporaryDirectory(dir=path) as tmp:
        replacement = Path(tmp) / generated.name
        replacement.write_text(json.dumps(current, indent=2) + "\n")
        replacement.chmod(0o600)
        if generated.is_symlink() or generated.read_bytes() != before:
            raise SystemExit("The private platform inputs changed during verification.")
        replacement.replace(generated)
    print("Updated the verified platform target. Run init platform and review a fresh plan.")


def check_retirement(root):
    # Import only on teardown so preflight still works before Kubernetes exists.
    from scripts.cluster_client import Client
    from scripts.retire import assert_retired
    assert_retired(Client(root))


def main():
    os.umask(0o077)
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("preflight", "init", "refresh-platform"))
    parser.add_argument("layer", nargs="?", choices=LAYERS)
    parser.add_argument("--plan", help="Recheck the named saved plan before applying.")
    parser.add_argument("--revisions", nargs="+", default=(), help="Recorded Cloud Run revisions, A then B.")
    parser.add_argument("--retire-phase", choices=RUN_PHASES, help="Last applied phase for Cloud Run retirement.")
    parser.add_argument("--previous-location", help="Confirm the previous region or zone after retirement.")
    args = parser.parse_args()
    if args.previous_location is not None and args.action != "refresh-platform":
        parser.error("--previous-location requires refresh-platform.")
    if args.plan is not None:
        names = RUN_PHASES if args.layer == "cloud-run" else (args.layer,)
        if (args.action != "preflight" or args.layer not in ("cluster", "platform", "cloud-run")
                or args.plan not in {"retire.tfplan", *(name + ".tfplan" for name in names)}):
            parser.error("--plan requires preflight and a matching cluster, platform or Cloud Run plan.")
    if args.revisions and (args.layer != "cloud-run" or not args.plan):
        parser.error("--revisions requires a Cloud Run plan.")
    if bool(args.retire_phase) != (args.layer == "cloud-run" and args.plan == "retire.tfplan"):
        parser.error("--retire-phase is required only for a Cloud Run retirement plan.")
    if args.action == "init" and not args.layer:
        parser.error("init requires a layer.")
    if args.action == "refresh-platform" and args.layer:
        parser.error(f"{args.action} takes no layer.")
    root = Path(__file__).resolve().parents[1] / "infra"
    check_checkout(root)
    account = preflight(root)
    if args.action == "preflight" and not args.layer:
        print("Verified gcloud and ADC user:", account)
        return
    bootstrap = root / "bootstrap/dev"
    project = output(bootstrap, "project_id")
    bucket = output(bootstrap, "state_bucket")
    if (not re.fullmatch(r"[a-z][a-z0-9-]{4,28}[a-z0-9]", project)
            or not re.fullmatch(r"tfstate-dev-[a-f0-9]{24}", bucket)):
        raise SystemExit("Unexpected bootstrap outputs.")
    check_backend(bootstrap, bucket, "dev/bootstrap")
    if args.action == "init":
        initialize(root, args.layer, project, bucket)
    elif args.action == "preflight":
        check_layer(root, args.layer, project, bucket, args.plan, args.revisions, args.retire_phase)
        print("Verified user, project and layer:", account, project, args.layer)
    else:
        refresh_platform(root, project, bucket, args.previous_location)


if __name__ == "__main__":
    try:
        main()
    except (OSError, subprocess.SubprocessError, ValueError, KeyError):
        sys.exit("Stopped. Check the current root, backend and private inputs before retrying.")
