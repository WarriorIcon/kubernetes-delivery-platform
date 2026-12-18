"""Render the operator baseline without connecting to a cluster."""

from pathlib import Path
import subprocess
import unittest

import yaml


class NamespaceTests(unittest.TestCase):
    def test_namespace_boundaries(self):
        for namespace, pods, cpu, ram, storage, claims in (
            ("app-dev", "16", "2", "4Gi", "0", "0"),
            ("data-dev", "3", "1", "2Gi", "10Gi", "1"),
        ):
            base = Path(__file__).resolve().parents[1] / "deploy/kubernetes-baseline/namespaces" / namespace
            docs = list(yaml.safe_load_all(subprocess.check_output(["kubectl", "kustomize", base])))
            objects = {obj["kind"]: obj for obj in docs}
            self.assertEqual(len(docs), 6)
            self.assertTrue(all(x["metadata"]["labels"]["app.kubernetes.io/managed-by"] == "kdp-bootstrap"
                                for x in docs))
            self.assertTrue(all(x["metadata"]["namespace"] == namespace for x in docs if x["kind"] != "Namespace"))
            boundary = objects["Namespace"]["metadata"]
            self.assertEqual(boundary["name"], namespace)
            self.assertNotIn("namespace", boundary)
            self.assertEqual(boundary["labels"]["app.kubernetes.io/component"], "namespace")
            for action in ("enforce", "warn", "audit"):
                self.assertEqual(boundary["labels"][f"pod-security.kubernetes.io/{action}"], "restricted")
            accounts = {x["metadata"]["name"]: x for x in docs if x["kind"] == "ServiceAccount"}
            self.assertEqual(set(accounts), {"default", "runtime"})
            self.assertEqual(accounts["default"]["metadata"]["labels"]["app.kubernetes.io/component"], "default-account")
            for obj in accounts.values():
                self.assertIs(obj["automountServiceAccountToken"], False)
            self.assertEqual(objects["NetworkPolicy"]["metadata"]["name"], "default-deny-ingress")
            self.assertEqual(objects["NetworkPolicy"]["spec"], {"podSelector": {}, "policyTypes": ["Ingress"]})
            self.assertEqual(objects["ResourceQuota"]["spec"]["hard"], {
                "pods": pods, "requests.cpu": cpu, "requests.memory": ram, "requests.storage": storage,
                "persistentvolumeclaims": claims, "services.loadbalancers": "0", "services.nodeports": "0",
            })
            for rule in objects["Role"]["rules"]:
                self.assertEqual(rule["verbs"], ["get", "list", "watch"])
                self.assertFalse({"*", "secrets", "pods/log", "pods/exec"}.intersection(rule["resources"]))
