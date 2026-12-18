"""Verify the named kubeconfig target against the live GKE DNS endpoint."""

import json
from pathlib import Path
import re
import subprocess


def _read(command):
    # Tool output and diagnostics can contain private account or cluster details.
    try:
        return subprocess.check_output(
            command, text=True, timeout=30, stdin=subprocess.DEVNULL, stderr=subprocess.DEVNULL
        )
    except (OSError, subprocess.SubprocessError, UnicodeError):
        raise SystemExit(f"Could not verify the platform target with {command[0]}.") from None


def _named(entries, name, kind):
    if not isinstance(entries, list) or not isinstance(name, str) or not name:
        raise SystemExit(f"Missing kubeconfig {kind}.")
    matches = [row.get(kind) for row in entries if isinstance(row, dict) and row.get("name") == name]
    if len(matches) != 1 or not isinstance(matches[0], dict):
        raise SystemExit(f"Expected one matching kubeconfig {kind}.")
    return matches[0]


def verify_target(kubeconfig, project, location, name, cluster_root):
    """Return the verified server URL or stop before platform access."""
    path = Path(kubeconfig)
    if not path.is_absolute() or path.is_symlink() or not path.is_file():
        raise SystemExit("Fetch credentials into the dedicated dev kubeconfig first.")
    if name != "kdp-dev" or not project or not re.fullmatch(
        r"[a-z]+-[a-z]+[0-9]+(?:-[a-z])?", location or ""
    ):
        raise SystemExit("Expected the dev cluster, project and location.")

    # Use the named GKE context regardless of the current context.
    view = _read(["kubectl", "config", "view", f"--kubeconfig={path}", "-o", "json"])
    try:
        config = json.loads(view)
    except ValueError:
        raise SystemExit("Could not parse the dedicated dev kubeconfig.") from None
    if not isinstance(config, dict):
        raise SystemExit("Expected a kubeconfig object.")
    context = _named(config.get("contexts"), f"gke_{project}_{location}_{name}", "context")
    cluster = _named(config.get("clusters"), context.get("cluster"), "cluster")

    # GKE DNS endpoints use public CAs. Reject redirects and alternate trust settings.
    overrides = ("proxy-url", "tls-server-name", "certificate-authority", "certificate-authority-data")
    if cluster.get("insecure-skip-tls-verify", False) is not False or any(cluster.get(k) for k in overrides):
        raise SystemExit("Unexpected TLS or proxy setting. Refresh the dev kubeconfig with --dns-endpoint.")

    host = _read([
        "gcloud", "container", "clusters", "describe", name,
        f"--project={project}", f"--location={location}",
        "--format=value(controlPlaneEndpointsConfig.dnsEndpointConfig.endpoint)",
    ]).rstrip("\r\n")
    if len(host) > 253 or not re.fullmatch(r"(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+gke\.goog", host):
        raise SystemExit("GKE did not return a valid DNS endpoint for the dev cluster.")
    server = f"https://{host}"
    if cluster.get("server") != server:
        raise SystemExit("The named kubeconfig server differs from the live dev cluster DNS endpoint.")
    # A fresh get-credentials call could also match a replacement cluster with the
    # same name. Compare its unique endpoint with the original Terraform record.
    raw = _read(["terraform", f"-chdir={cluster_root}", "show", "-json"])
    try:
        modules = json.loads(raw)["values"]["root_module"]["child_modules"]
        state, = (r["values"] for m in modules for r in m["resources"]
                  if r["address"] == "module.gke.google_container_cluster.this")
        dns = state["control_plane_endpoints_config"][0]["dns_endpoint_config"][0]
        if (state["project"], state["location"], state["name"], dns["endpoint"]) != (project, location, name, host):
            raise ValueError
    except (KeyError, ValueError, IndexError, TypeError):
        raise SystemExit("Check GKE identity. Expected the cluster and DNS endpoint recorded in Terraform state.") from None
    return server
