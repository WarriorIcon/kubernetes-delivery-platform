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
            f"--context=gke_{self.project}_{cfg['location']}_kdp-dev", "--server=" + cfg["cluster_server"],
        ]

    def __call__(self, *args, stdin=None):
        # Secret data goes only over stdin. Suppress diagnostics that could echo a rejected manifest.
        result = subprocess.run(
            [*self.command, *args], text=True, check=True, input=stdin, stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL if stdin is not None else None, timeout=780,
        )
        return result.stdout


def verified():
    """Give database setup and retirement the same target checks as Terraform."""
    os.umask(0o077)
    repo = Path(__file__).resolve().parents[1]
    if subprocess.run([sys.executable, "-m", "scripts.dev", "preflight", "platform"], cwd=repo).returncode:
        raise SystemExit("Platform preflight failed. No workload changes made.")
    root = repo / "infra"
    return root, Client(root)


# Argo's controller label alone is shared by unrelated Applications.
TRACKING = {
    f"{kind}/{name}": f"{name}:{resource}:lab-dev/{name}"
    for name in ("url-shortener", "http-service")
    for kind, resource in (("deployment", "apps/Deployment"), ("service", "/Service"),
                           ("hpa", "autoscaling/HorizontalPodAutoscaler"))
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
