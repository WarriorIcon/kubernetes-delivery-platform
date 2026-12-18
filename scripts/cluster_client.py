"""Bind kubectl to the verified GKE endpoint from the active cluster."""

import os
from pathlib import Path
import sys
import subprocess


class Client:
    """Construct only after the operator preflight has validated these inputs."""

    def __init__(self, cfg):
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


def verified(*, retiring=False):
    """Give database setup and retirement the same target checks as Terraform."""
    os.umask(0o077)
    repo = Path(__file__).resolve().parents[1]
    # database.py and retire.py can also be invoked directly from the checkout.
    if not __package__:
        sys.path.insert(0, str(repo))
    from scripts.dev import platform_target, verified_project

    root = repo / "infra"
    cmd = ["bash", "scripts/namespaces.sh", "verify"]
    if retiring:
        cmd[-1] = "inspect"
    subprocess.run(cmd, cwd=repo, check=True)
    _, project, bucket = verified_project(root)
    return root, Client(platform_target(root, project, bucket))


# Argo's controller label alone is shared by unrelated Applications.
TRACKING = {"deployment": "apps/Deployment", "service": "/Service",
            "hpa": "autoscaling/HorizontalPodAutoscaler"}


def owned(kube, namespace, resource, manager):
    """Return False for absence and stop on any ownership ambiguity."""
    fmt = 'go-template={{.metadata.name}}:{{index .metadata.labels "app.kubernetes.io/managed-by"}}'
    expected = resource.split("/")[1] + ":" + manager
    if manager == "argocd":
        fmt += ':{{index .metadata.annotations "argocd.argoproj.io/tracking-id"}}'
        kind, name = resource.split("/")
        expected += f":{name}:{TRACKING[kind]}:{namespace}/{name}"
    actual = kube("-n", namespace, "get", resource, "--ignore-not-found", "-o", fmt).strip()
    if actual and actual != expected:
        raise SystemExit(f"Refusing unowned {namespace}/{resource}. Verify its labels and tracking ID.")
    return bool(actual)
