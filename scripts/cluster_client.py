"""Bind kubectl to the same verified GKE target used by the platform provider."""

import json
import os
from pathlib import Path
import sys
import subprocess


class Client:
    """Construct only after the operator preflight has validated these inputs."""

    def __init__(self, root):
        cfg = json.loads((root / "live/dev/platform/upstream.auto.tfvars.json").read_text())
        self.project = cfg["project_id"]
        self.command = [
            "kubectl", "--kubeconfig=" + cfg["kubeconfig_path"],
            f"--context=gke_{self.project}_{cfg['zone']}_kdp-dev", "--server=" + cfg["cluster_server"],
        ]

    def __call__(self, *args, stdin=None):
        # Secret data goes only over stdin. Suppress diagnostics that could echo a rejected manifest.
        result = subprocess.run(
            [*self.command, *args], text=True, check=True, input=stdin, stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL if stdin is not None else None, timeout=390,
        )
        return result.stdout


def verified():
    """Give database setup and retirement the same target checks as Terraform."""
    os.umask(0o077)
    root = Path.home() / ".local/share/kdp/dev/infra"
    if Path(__file__).resolve() != root / "scripts/cluster_client.py":
        raise SystemExit("Run the script from the reviewed private export.")
    if subprocess.run([sys.executable, str(root / "dev.py"), "preflight", "platform"]).returncode:
        raise SystemExit("Platform preflight failed. No workload changes made.")
    return root, Client(root)


# Argo's controller label alone is shared by unrelated Applications.
TRACKING = {
    "deployment/url-shortener": "url-shortener:apps/Deployment:lab-dev/url-shortener",
    "service/url-shortener": "url-shortener:/Service:lab-dev/url-shortener",
}


def owned(kube, namespace, resource, manager):
    """Return False for absence and stop on any ownership ambiguity."""
    fmt = 'go-template={{.metadata.name}}:{{index .metadata.labels "app.kubernetes.io/managed-by"}}'
    expected = resource.split("/")[1] + ":" + manager
    if manager == "argocd":
        fmt += ':{{index .metadata.annotations "argocd.argoproj.io/tracking-id"}}'
        expected += ":" + TRACKING[resource]
    actual = kube("-n", namespace, "get", resource, "--ignore-not-found", "-o", fmt).strip()
    if actual and actual != expected:
        raise SystemExit(f"Refusing unowned {namespace}/{resource}. Verify its labels and tracking ID.")
    return bool(actual)
