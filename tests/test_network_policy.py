"""Check each platform policy against the pods it selects, without contacting GKE."""

from pathlib import Path
import shutil
import subprocess
import unittest

import yaml


DEPLOY = Path(__file__).resolve().parents[1] / "deploy"
POLICIES = DEPLOY / "platform/network-policies"
APP = "app.kubernetes.io/name"
API, DB = "lab-dev", "lab-dev-db"

# Policy name → source namespace and pod, destination namespace and pod, TCP port.
ROUTES = {
    "url-shortener": {
        "probe-to-api": (API, "probe", API, "url-shortener", 8080),
        "api-to-database": (API, "url-shortener", DB, "postgres", 5432),
        "migrate-to-database": (DB, "migrate", DB, "postgres", 5432),
    },
    "http-service": {"client-to-http": (API, "http-client", API, "http-service", "http")},
}


class NetworkPolicyTests(unittest.TestCase):
    def test_only_reviewed_ingress_paths(self):
        for workload, routes in ROUTES.items():
            policies = list(yaml.safe_load_all((POLICIES / f"{workload}.yaml").read_text()))
            self.assertCountEqual([p["metadata"]["name"] for p in policies], routes.keys())
            for policy in policies:
                name = policy["metadata"]["name"]
                with self.subTest(workload=workload, policy=name):
                    source_ns, source, target_ns, target, port = routes[name]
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

    def check_pods(self, workload, objects):
        pods = {}
        for obj in objects:
            if obj["kind"] not in {"Pod", "Job", "Deployment", "StatefulSet"}:
                continue
            pod = obj if obj["kind"] == "Pod" else obj["spec"]["template"]
            pods[obj["metadata"]["namespace"], pod["metadata"]["labels"][APP]] = pod["spec"]
        for source_ns, source, target_ns, target, port in ROUTES[workload].values():
            self.assertIn((source_ns, source), pods)
            [container] = pods[target_ns, target]["containers"]
            field = "name" if isinstance(port, str) else "containerPort"
            self.assertIn(port, [p[field] for p in container["ports"] if p.get("protocol", "TCP") == "TCP"])

    def test_shortener_pods_match_across_rollouts(self):
        objects = list(yaml.safe_load_all((DEPLOY / "database/postgres.yaml").read_text()))
        objects.append(yaml.safe_load((DEPLOY / "database/migrate.yaml").read_text()))
        objects.extend(yaml.safe_load_all(subprocess.check_output(["kubectl", "kustomize", str(DEPLOY / "probe")])))
        for phase in ("a", "b"):
            rendered = subprocess.check_output(["kubectl", "kustomize", str(DEPLOY / "shortener" / phase)])
            self.check_pods("url-shortener", objects + list(yaml.safe_load_all(rendered)))

    @unittest.skipUnless(shutil.which("helm"), "Helm is required to render the HTTP service")
    def test_http_policy_targets_the_named_port(self):
        chart = DEPLOY / "http-service"
        rendered = subprocess.check_output(["helm", "template", "http-service", str(chart), "--namespace", API])
        client = yaml.safe_load((DEPLOY / "checks/http-client.yaml").read_text())
        self.assertFalse(client["spec"]["automountServiceAccountToken"])
        self.assertEqual(client["spec"]["activeDeadlineSeconds"], 300)
        self.check_pods("http-service", [client, *yaml.safe_load_all(rendered)])
