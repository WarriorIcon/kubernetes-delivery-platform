"""Prepare a private copy, connect its Terraform roots and retire disposable dev resources."""

import argparse
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory

LAYERS = ("foundation", "cluster", "platform", "cloud-run")
ROOTS = ("bootstrap/dev",) + tuple(f"live/dev/{layer}" for layer in LAYERS)
MODULES = ("project", "network", "gke-cluster", "kube-baseline", "cloud-run")


def prepare(repo, destination):
    """Copy only reviewed source. Never update an existing run in place."""
    if destination.exists() or destination.is_symlink():
        raise SystemExit("Private directory exists. Resume it or review the upgrade procedure.")
    if any((p / ".git").exists() for p in destination.resolve().parents):
        raise SystemExit("Choose a home directory outside Git.")
    previous = destination.parent / "bootstrap"
    if (previous / "backend.tf").exists() or any(previous.glob("*.tfstate*")) or any(previous.glob("*.tfplan")):
        raise SystemExit("An older bootstrap exists. Inspect its state before preparing another copy.")
    source = repo / "infra"
    destination.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    with TemporaryDirectory(dir=destination.parent) as tmp:
        root = Path(tmp) / "infra"
        for rel in ROOTS:
            src, dst = source / rel, root / rel
            dst.mkdir(parents=True)
            for file in [*src.glob("*.tf"), src / ".terraform.lock.hcl"]:
                if file.is_symlink() or file.name.endswith("override.tf"):
                    raise SystemExit("Refusing a symlink or override in " + rel)
                shutil.copyfile(file, dst / file.name)
        for module in MODULES:
            dst = root / "modules" / module
            dst.mkdir(parents=True)
            for file in (source / "modules" / module).glob("*.tf"):
                if file.is_symlink() or file.name.endswith("override.tf"):
                    raise SystemExit("Unexpected module input in " + module)
                shutil.copyfile(file, dst / file.name)
        bootstrap = root / "bootstrap/dev"
        (bootstrap / "backend.tf").rename(bootstrap / "backend.tf.pending")
        shutil.copyfile(source / "bootstrap/dev/terraform.tfvars.example", bootstrap / "terraform.tfvars")
        shutil.copyfile(repo / "scripts/dev.py", root / "dev.py")
        root.rename(destination)
    print("Private source ready. Edit", destination / "bootstrap/dev/terraform.tfvars")


def output(path, key):
    return subprocess.check_output(
        ["terraform", "output", "-raw", key], cwd=path, text=True
    ).strip()


def check_backend(path, bucket, prefix):
    # Inspect only Terraform's backend metadata, never print its contents.
    backend = json.loads((path / ".terraform/terraform.tfstate").read_text())["backend"]
    config = backend["config"]
    if (backend["type"], config["bucket"], config["prefix"]) != ("gcs", bucket, prefix):
        raise SystemExit("Unexpected backend for " + prefix)
    if subprocess.check_output(["terraform", "workspace", "show"], cwd=path, text=True).strip() != "default":
        raise SystemExit("Expected the default workspace in " + prefix)


def check_environment(private):
    # Keep the documented ADC and kubeconfig paths. Reject alternate identities,
    # endpoint redirects and Terraform debug logs before reading private state.
    prefixes = (
        "TF_CLI_ARGS", "TF_VAR_", "TF_LOG", "KUBE_", "GOOGLE_BACKEND_", "CLOUDSDK_AUTH_",
    )
    overrides = {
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
        or config.is_symlink()
        or adc.is_symlink()
        or not adc.is_file()
        or adc.stat().st_size == 0
    ):
        raise SystemExit("Restore the private gcloud configuration and ADC from the dev guide.")


def check_inputs(path):
    """Only the generated handoff can supply automatic inputs in a live root."""
    for pattern in ("terraform.tfvars", "terraform.tfvars.json", "*.auto.tfvars", "*.auto.tfvars.json"):
        for file in path.glob(pattern):
            if file.is_symlink() or file.name != "upstream.auto.tfvars.json":
                raise SystemExit("Unexpected automatic variable file in " + path.name)


def inputs(root, layer, project, bucket):
    # Cloud Run and the GKE foundation each depend only on shared bootstrap.
    values = {"project_id": project}
    if layer == "cluster":
        previous = root / "live/dev/foundation"
        check_backend(previous, bucket, "dev/foundation")
        values["node_service_account"] = output(previous, "node_service_account")
    if layer == "platform":
        previous = root / "live/dev/cluster"
        check_backend(previous, bucket, "dev/cluster")
        values["zone"] = output(previous, "location")
        values["kubeconfig_path"] = str(root.parent / "kubeconfig")
        if not Path(values["kubeconfig_path"]).is_file():
            raise SystemExit("Fetch credentials for the dev cluster first.")
    return values


def initialize(root, layer, project, bucket):
    path = root / "live/dev" / layer
    check_inputs(path)
    values = inputs(root, layer, project, bucket)
    generated = path / "upstream.auto.tfvars.json"
    if generated.exists() and json.loads(generated.read_text()) != values:
        raise SystemExit("Upstream values changed. Inspect the existing state and inputs first.")
    subprocess.run(["terraform", "init", "-input=false", "-lockfile=readonly",
                    "-backend-config=bucket=" + bucket], cwd=path, check=True)
    check_backend(path, bucket, "dev/" + layer)
    if not generated.exists():
        with generated.open("x") as stream:
            json.dump(values, stream, indent=2)
            stream.write("\n")
    print("Ready for a manual plan in", path)


def down_gke(root, project, bucket):
    """Retire the Kubernetes baseline and GKE cluster only, one interactive plan at a time."""
    if not sys.stdin.isatty():
        raise SystemExit("Teardown requires an interactive terminal.")
    live = root / "live/dev"
    for layer in ("platform", "cluster"):
        path = live / layer
        check_inputs(path)
        check_backend(path, bucket, "dev/" + layer)
        if json.loads((path / "upstream.auto.tfvars.json").read_text()) != inputs(root, layer, project, bucket):
            raise SystemExit("Review the private inputs in " + layer)
    zone = output(live / "cluster", "location")
    context = "gke_" + project + "_" + zone + "_kdp-dev"
    if output(live / "cluster", "cluster_name") != "kdp-dev" or output(live / "platform", "context") != context:
        raise SystemExit("Platform context does not match the cluster.")
    print("Retiring dev platform and cluster only:", context)
    print("Cloud Run has independent state and remains untouched.")
    print("First retire GitOps workloads and check persistent disks and external services.")
    if input("Confirm both checks by typing the dev project ID: ") != project:
        raise SystemExit("Cancelled.")
    for layer in ("platform", "cluster"):
        # Terraform displays its plan and requires fresh approval for each state.
        subprocess.run(["terraform", "destroy"], cwd=live / layer, check=True)


def main():
    os.umask(0o077)
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("prepare", "init", "down-gke"))
    parser.add_argument("layer", nargs="?", choices=LAYERS)
    args = parser.parse_args()
    if (args.action == "init") != bool(args.layer):
        parser.error("Only init takes a layer, and it requires one.")
    root = Path.home() / ".local/share/kdp/dev/infra"
    here = Path(__file__).resolve().parent
    if args.action == "prepare":
        prepare(here.parent, root)
        return
    if here != root.resolve():
        raise SystemExit("Run the reviewed dev.py from the private copy.")
    check_environment(root.parent)
    bootstrap = root / "bootstrap/dev"
    project = output(bootstrap, "project_id")
    bucket = output(bootstrap, "state_bucket")
    if not project or not re.fullmatch(r"tfstate-dev-[a-f0-9]{24}", bucket):
        raise SystemExit("Unexpected bootstrap outputs.")
    check_backend(bootstrap, bucket, "dev/bootstrap")
    if args.action == "init":
        initialize(root, args.layer, project, bucket)
    else:
        down_gke(root, project, bucket)


if __name__ == "__main__":
    try:
        main()
    except (OSError, subprocess.CalledProcessError, ValueError, KeyError) as exc:
        sys.exit("Stopped. Review the current root before retrying. " + str(exc))
