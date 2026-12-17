"""Check effective controller and dashboard grants in each destination namespace."""

from pathlib import Path
import unittest

import yaml


ARGO = Path(__file__).resolve().parents[1] / "deploy/argocd"
READ = {"get", "list", "watch"}


class ArgoAccessTests(unittest.TestCase):
    def test_cluster_template_uses_the_local_identity(self):
        cluster = yaml.safe_load((ARGO / "cluster.yaml").read_text())
        self.assertEqual(cluster["stringData"], {
            "name": "in-cluster", "namespaces": "lab-dev", "clusterResources": "false",
            "server": "https://kubernetes.default.svc", "config": "{}",
        })

    def grants(self, filename, namespace):
        objects = list(yaml.safe_load_all((ARGO / filename).read_text()))
        roles = {o["metadata"]["name"]: o["rules"] for o in objects if o["kind"] == "Role"}
        permissions = {}
        for obj in objects:
            self.assertEqual(obj["metadata"]["namespace"], namespace)
            if obj["kind"] == "Role":
                continue
            self.assertEqual(obj["kind"], "RoleBinding")
            self.assertEqual(obj["roleRef"]["kind"], "Role")
            for subject in obj["subjects"]:
                self.assertEqual((subject["kind"], subject["namespace"]), ("ServiceAccount", "argocd"))
                grants = permissions.setdefault(subject["name"], {})
                for rule in roles[obj["roleRef"]["name"]]:
                    names = tuple(sorted(rule.get("resourceNames", [])))
                    for group in rule["apiGroups"]:
                        for resource in rule["resources"]:
                            grants.setdefault((group, resource, names), set()).update(rule["verbs"])
        return permissions

    def test_workload_access_is_limited_to_three_writable_kinds(self):
        managed = {("apps", "deployments"), ("", "services"), ("autoscaling", "horizontalpodautoscalers")}
        visible = managed | {("", "pods"), ("", "events"), ("apps", "replicasets")}
        reconcile = READ | {"create", "update", "patch", "delete"}
        self.assertEqual(self.grants("access.yaml", "lab-dev"), {
            "argocd-server": {(*res, ()): READ for res in visible},
            "argocd-application-controller": {
                (*res, ()): reconcile if res in managed else READ for res in visible
            },
        })

    def test_policy_grants_exclude_deletion_and_changes_to_default_deny(self):
        policies = ("networking.k8s.io", "networkpolicies", ())
        for filename, namespace, names in (
            ("network-access.yaml", "lab-dev", ("client-to-http", "probe-to-api")),
            ("network-db-access.yaml", "lab-dev-db", ("api-to-database", "migrate-to-database")),
        ):
            with self.subTest(namespace=namespace):
                # The controller needs a consistent watch set across registered namespaces.
                cache = {}
                if namespace == "lab-dev-db":
                    kinds = {("", "services"), ("", "pods"), ("apps", "deployments"),
                             ("apps", "replicasets"), ("autoscaling", "horizontalpodautoscalers")}
                    cache = {(*kind, ()): {"list", "watch"} for kind in kinds}
                self.assertEqual(self.grants(filename, namespace), {
                    "argocd-server": {policies: READ},
                    "argocd-application-controller": {
                        **cache, policies: READ | {"create"},
                        ("networking.k8s.io", "networkpolicies", names): {"patch", "update"},
                    },
                })
