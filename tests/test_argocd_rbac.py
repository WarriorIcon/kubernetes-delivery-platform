"""Check effective controller and dashboard grants in each destination namespace."""

from pathlib import Path
import unittest

import yaml


ARGO = Path(__file__).resolve().parents[1] / "deploy/argocd"
READ = {"get", "list", "watch"}


class ArgoAccessTests(unittest.TestCase):
    def test_cluster_template_uses_the_local_identity(self):
        cluster = yaml.safe_load((ARGO / "bootstrap/cluster.yaml").read_text())
        self.assertEqual(cluster["stringData"], {
            "name": "in-cluster", "namespaces": "argocd,app-dev", "clusterResources": "false",
            "server": "https://kubernetes.default.svc", "config": "{}",
        })

    def grants(self, filename, namespace):
        objects = list(yaml.safe_load_all((ARGO / "rbac" / filename).read_text()))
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
        self.assertEqual(self.grants("app-dev-workloads.yaml", "app-dev"), {
            "argocd-server": {(*res, ()): READ for res in visible},
            "argocd-application-controller": {
                **{(*res, ()): reconcile if res in managed else READ for res in visible},
                ("argoproj.io", "applications", ()): {"list", "watch"},
                ("argoproj.io", "applicationsets", ()): {"list", "watch"},
            },
        })

    def test_root_only_adds_controller_cache_reads(self):
        monitored = {("apps", "replicasets"), ("", "pods"), ("", "services"),
                     ("autoscaling", "horizontalpodautoscalers"), ("networking.k8s.io", "networkpolicies")}
        self.assertEqual(self.grants("argocd-cache.yaml", "argocd"), {
            "argocd-application-controller": {(*res, ()): {"list", "watch"} for res in monitored},
        })

    def test_policy_grants_exclude_deletion_and_changes_to_default_deny(self):
        policies = ("networking.k8s.io", "networkpolicies", ())
        for filename, namespace, names in (
            ("app-dev-network.yaml", "app-dev", ("client-to-http",)),
            ("data-dev-network.yaml", "data-dev", ("api-to-database", "migrate-to-database")),
        ):
            with self.subTest(namespace=namespace):
                # The controller needs a consistent watch set across registered namespaces.
                cache = {}
                if namespace == "data-dev":
                    kinds = {("", "services"), ("", "pods"), ("apps", "deployments"),
                             ("apps", "replicasets"), ("autoscaling", "horizontalpodautoscalers"),
                             ("argoproj.io", "applications"), ("argoproj.io", "applicationsets")}
                    cache = {(*kind, ()): {"list", "watch"} for kind in kinds}
                self.assertEqual(self.grants(filename, namespace), {
                    "argocd-server": {policies: READ, **(
                        {("", "events", ()): {"list"}} if namespace == "data-dev" else {}
                    )},
                    "argocd-application-controller": {
                        **cache, policies: READ | {"create"},
                        ("networking.k8s.io", "networkpolicies", names): {"patch", "update"},
                    },
                })
