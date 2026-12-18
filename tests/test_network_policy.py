"""Check each platform policy against the pods it selects, without contacting GKE."""

from pathlib import Path
import shutil
import subprocess
import unittest

import yaml


ROOT = Path(__file__).resolve().parents[1]
OVERLAYS = ROOT / "kubernetes-baseline/network-policies/overlays"
APPLICATIONS = sorted(app for app in (ROOT / "applications").iterdir() if (app / "dev").is_dir())
APP = "app.kubernetes.io/name"
API, DB = "app-dev", "data-dev"


def routes(app):
    """Policy name → source namespace and pod, destination namespace and pod, TCP port."""
    client = "probe" if (app / "dev/probe").is_dir() else "http-client"
    expected = {"client-to-http": (API, client, API, app.name, "http")}
    if (app / "dev/migrate.yaml").exists():
        expected["api-to-database"] = (API, app.name, DB, "postgres", 5432)
        expected["migrate-to-database"] = (DB, "migrate", DB, "postgres", 5432)
    return expected


def kustomize(path):
    rendered = subprocess.check_output(["kubectl", "kustomize", str(path)])
    return list(yaml.safe_load_all(rendered))


class NetworkPolicyTests(unittest.TestCase):
    def test_only_reviewed_ingress_paths(self):
        self.assertTrue(APPLICATIONS)
        for app in APPLICATIONS:
            overlay = OVERLAYS / app.name
            self.assertEqual((overlay / "postgres.yaml").exists(), (app / "dev/migrate.yaml").exists(), app.name)
            policies = kustomize(overlay)
            expected = routes(app)
            self.assertCountEqual([p["metadata"]["name"] for p in policies], expected.keys(), app.name)
            for policy in policies:
                name = policy["metadata"]["name"]
                with self.subTest(workload=app.name, policy=name):
                    source_ns, source, target_ns, target, port = expected[name]
                    # A second peer would turn the namespace AND pod match into OR.
                    peer = {
                        "namespaceSelector": {"matchLabels": {"kubernetes.io/metadata.name": source_ns}},
                        "podSelector": {"matchLabels": {APP: source}},
                    }
                    self.assertEqual(policy, {
                        "apiVersion": "networking.k8s.io/v1",
                        "kind": "NetworkPolicy",
                        "metadata": {"name": name, "namespace": target_ns,
                                     "labels": {"app.kubernetes.io/managed-by": "argocd"}},
                        "spec": {
                            "podSelector": {"matchLabels": {APP: target}},
                            "policyTypes": ["Ingress"],
                            "ingress": [{"from": [peer], "ports": [{"protocol": "TCP", "port": port}]}],
                        },
                    })

    def check_pods(self, app, objects):
        pods = {}
        for obj in objects:
            if obj["kind"] not in {"Pod", "Job", "Deployment", "StatefulSet"}:
                continue
            pod = obj if obj["kind"] == "Pod" else obj["spec"]["template"]
            pods[obj["metadata"]["namespace"], pod["metadata"]["labels"][APP]] = pod["spec"]
        for source_ns, source, target_ns, target, port in routes(app).values():
            self.assertIn((source_ns, source), pods)
            [container] = pods[target_ns, target]["containers"]
            field = "name" if isinstance(port, str) else "containerPort"
            self.assertIn(port, [p[field] for p in container["ports"] if p.get("protocol", "TCP") == "TCP"])

    def test_http_client_is_time_limited_and_has_no_api_token(self):
        client = yaml.safe_load((ROOT / "kubernetes-baseline/checks/http-client.yaml").read_text())
        self.assertFalse(client["spec"]["automountServiceAccountToken"])
        self.assertEqual(client["spec"]["activeDeadlineSeconds"], 300)

    @unittest.skipUnless(shutil.which("helm"), "Helm is required to render the HTTP application")
    def test_allowed_peers_and_ports_match_every_release(self):
        chart = ROOT / "helm/charts/http-application"
        for app in APPLICATIONS:
            if (app / "dev/probe").is_dir():
                peers = kustomize(app / "dev/probe")
            else:
                peers = [yaml.safe_load((ROOT / "kubernetes-baseline/checks/http-client.yaml").read_text())]
            if (app / "dev/migrate.yaml").exists():
                peers.extend(yaml.safe_load_all((ROOT / "kubernetes-baseline/databases/postgres.yaml").read_text()))
                peers.append(yaml.safe_load((app / "dev/migrate.yaml").read_text()))
            command = ["helm", "template", app.name, str(chart), "--namespace", API]
            command.extend(["--values", str(app / "dev/values.yaml"), "--values", str(app / "dev/image.yaml")])
            candidate = ROOT / "examples/release-a-b" / app.name / "release-b.yaml"
            for override in (None, candidate):
                if override and not override.exists():
                    continue
                with self.subTest(workload=app.name, override=override):
                    rendered = subprocess.check_output(command + (["--values", str(override)] if override else []))
                    self.check_pods(app, peers + list(yaml.safe_load_all(rendered)))
