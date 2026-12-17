"""Exercise workload teardown against a stateful fake, including retry after PVC deletion."""

import json
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from scripts import retire as r
from scripts.cluster_client import Client


PROJECT = "example-delivery-dev"
APPLICATION = r.ARGO + "/orders"
POLICY_APP = r.ARGO + "/network-policy"
LOCK = {"repo": "https://github.com/example/platform.git", "revision": "a" * 40}
HTTP = {**LOCK, "workload": "http-service", "postgres": False, "candidate": "digest"}
LOCK.update(workload="orders", postgres=True, candidate="digest")
LOCK["image"] = "ghcr.io/example/go-orders@sha256:" + "b" * 64


class TargetTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)

    @patch("scripts.cluster_client.subprocess.run")
    def test_only_pinned_kubeconfig_context_and_server(self, run):
        path = self.root / "live/dev/platform"
        path.mkdir(parents=True)
        cfg = {"kubeconfig_path": "/private/kubeconfig", "project_id": "example-dev",
               "location": "us-central1", "cluster_server": "https://example.gke.goog"}
        (path / "upstream.auto.tfvars.json").write_text(json.dumps(cfg))
        Client(self.root)("create", "-f", "-", stdin="private payload")
        command = run.call_args.args[0]
        self.assertEqual(command[:4], ["kubectl", "--kubeconfig=/private/kubeconfig",
                                       "--context=gke_example-dev_us-central1_kdp-dev",
                                       "--server=https://example.gke.goog"])
        self.assertNotIn("private payload", command)
        self.assertEqual(run.call_args.kwargs["stderr"], subprocess.DEVNULL)

def application(name, project, **source):
    return {
        "metadata": {"name": name, "namespace": "argocd", "labels": {r.OWNER: r.MANAGER}},
        "spec": {
            "project": project,
            "source": {"repoURL": LOCK["repo"], "targetRevision": LOCK["revision"], **source},
            "destination": {"namespace": r.APP, "server": "https://kubernetes.default.svc"},
        },
    }


def policy(namespace, name):
    tracking = f"network-policy:networking.k8s.io/NetworkPolicy:{namespace}/{name}"
    return {"metadata": {"name": name, "namespace": namespace, "labels": {r.OWNER: "argocd"},
                         "annotations": {"argocd.argoproj.io/tracking-id": tracking}}}


class Cluster:
    def __init__(self):
        self.crd = True
        self.vpa = None
        self.application = application("orders", "delivery", path="deploy/charts/http-service",
                                       helm={"valueFiles": ["../../applications/orders/values.yaml"]})
        self.policy_app = application("network-policy", "platform-network", path="deploy/platform/overlays/orders")
        self.policies = {
            r.APP: [policy(r.APP, "client-to-http")],
            r.DB: [policy(r.DB, "api-to-database"), policy(r.DB, "migrate-to-database")],
        }
        self.claim = {
            "metadata": {"uid": "dev-uid", "namespace": r.DB, "name": r.CLAIM, "labels": {r.OWNER: r.MANAGER}},
            "spec": {"volumeName": "pvc-dev"},
        }
        self.volume = {
            "metadata": {"name": "pvc-dev"},
            "spec": {"persistentVolumeReclaimPolicy": "Delete",
                     "claimRef": {"namespace": r.DB, "name": r.CLAIM, "uid": "dev-uid"}},
        }
        self.owners = {(ns, name): owner for ns, name, owner in (r.managed_resources("orders") + r.DATABASE) + r.SECRETS}
        self.tracking = {
            "service/orders": "orders:/Service:app-dev/orders",
            "hpa/orders": "orders:autoscaling/HorizontalPodAutoscaler:app-dev/orders",
            "deployment/orders": "orders:apps/Deployment:app-dev/orders",
        }
        self.inventory = {r.APP: [], r.DB: []}
        self.failure = False
        self.changes = []

    def __call__(self, *args, stdin=None):
        if args[:2] == ("get", "crd/" + r.VPA):
            return "" if self.vpa is None else "crd/installed"
        if args[:4] == ("-n", r.APP, "get", r.VPA) or args[:4] == ("-n", r.DB, "get", r.VPA):
            return self.vpa
        if args[:2] == ("get", "crd/" + r.ARGO):
            return "crd/installed" if self.crd else ""
        if args[:2] == ("get", "pv"):
            return json.dumps({"items": [self.volume] if self.volume else []})
        if args[0] == "wait":
            if args[1:3] != ("--for=delete", "pv/pvc-dev") or self.claim:
                raise AssertionError("Wait for the expected disk after releasing its claim.")
            if self.failure:
                raise subprocess.CalledProcessError(1, args)
            self.volume = None
            self.changes.append("wait for disk")
            return ""
        _, ns, action, resource, *options = args
        if action == "delete":
            if "--wait=true" not in options:
                raise AssertionError("Expected blocking deletes.")
            if resource in (APPLICATION, r.ARGO + "/http-service", POLICY_APP):
                if "--cascade=orphan" not in options:
                    raise AssertionError("Detach first.")
                if resource == POLICY_APP:
                    self.policy_app = None
                else:
                    self.application = None
            elif resource.startswith("networkpolicy/"):
                name = resource.split("/")[1]
                self.policies[ns].remove(next(p for p in self.policies[ns] if p["metadata"]["name"] == name))
            elif resource == "pvc/" + r.CLAIM:
                self.claim = None
            else:
                del self.owners[ns, resource]
            self.changes.append(resource)
            return ""
        if action != "get":
            raise AssertionError("Unexpected operation.")
        if resource == r.ARGO:
            if not self.crd:
                raise AssertionError("CRD does not exist.")
            return json.dumps({"items": [a for a in (self.policy_app, self.application) if a]})
        if resource == "networkpolicies.networking.k8s.io":
            baseline = {"metadata": {"name": "default-deny-ingress", "namespace": ns}}
            return json.dumps({"items": [baseline, *self.policies[ns]]})
        if resource == r.INVENTORY:
            items = list(self.inventory[ns])
            if self.claim and ns == r.DB:
                items.append({"kind": "PersistentVolumeClaim", **self.claim})
            return json.dumps({"items": items})
        if resource == "pvc/" + r.CLAIM:
            return json.dumps(self.claim) if self.claim else ""
        if resource == "pod/postgres-0":
            return ""
        if not options[-1].startswith("go-template=") or ".data" in options[-1]:
            raise AssertionError("Read ownership metadata only.")
        owner = self.owners.get((ns, resource))
        if not owner:
            return ""
        suffix = ":" + self.tracking[resource] if "tracking-id" in options[-1] else ""
        return resource.split("/")[1] + ":" + owner + suffix


class RetirementTests(unittest.TestCase):
    def setUp(self):
        self.kube = Cluster()
        for target, value in (("builtins.input", PROJECT), ("scripts.retire.sys.stdin.isatty", True),
                              ("builtins.print", None)):
            mock = patch(target, return_value=value)
            mock.start()
            self.addCleanup(mock.stop)

    def test_detach_first_wait_for_disk_before_secrets_and_retry(self):
        r.retire(self.kube, PROJECT, LOCK)
        expected = [APPLICATION, POLICY_APP, *(name for _, name, _ in (r.managed_resources("orders") + r.DATABASE)),
                    "networkpolicy/client-to-http", "networkpolicy/api-to-database", "networkpolicy/migrate-to-database",
                    "pvc/" + r.CLAIM, "wait for disk", *(name for _, name, _ in r.SECRETS)]
        self.assertEqual(self.kube.changes, expected)
        r.retire(self.kube, PROJECT, LOCK)
        self.assertEqual(self.kube.changes, expected)
        r.assert_retired(self.kube)

    def test_optional_vpa_must_be_retired_explicitly(self):
        self.kube.vpa = "vpa/orders"
        with self.assertRaisesRegex(SystemExit, "VPA"):
            r.retire(self.kube, PROJECT, LOCK)
        with self.assertRaisesRegex(SystemExit, "VPA"):
            r.assert_retired(self.kube)
        self.assertFalse(self.kube.changes)
        self.kube.vpa = ""
        r.retire(self.kube, PROJECT, LOCK)

    def test_http_retirement_only_touches_http_and_its_policy(self):
        with self.assertRaisesRegex(SystemExit, "selected workload"):
            r.retire(self.kube, PROJECT, HTTP)
        self.assertFalse(self.kube.changes)
        self.kube.application = application("http-service", "delivery", path="deploy/charts/http-service",
                                            helm={"valueFiles": ["../../applications/http-service/values.yaml",
                                                                 "../../applications/http-service/release-b.yaml"]})
        self.kube.policy_app["spec"]["source"]["path"] = "deploy/platform/overlays/http-service"
        self.kube.policies = {r.APP: [policy(r.APP, "client-to-http")], r.DB: []}
        with self.assertRaisesRegex(SystemExit, "PersistentVolumeClaim"):
            r.retire(self.kube, PROJECT, HTTP)
        self.assertFalse(self.kube.changes)
        self.kube.claim = self.kube.volume = None
        self.kube.owners = {(ns, resource): owner
                            for ns, resource, owner in r.managed_resources("http-service")}
        self.kube.tracking = {k.replace("orders", "http-service"): v.replace("orders", "http-service")
                              for k, v in self.kube.tracking.items()}
        r.retire(self.kube, PROJECT, HTTP)
        self.assertEqual(self.kube.changes, [r.ARGO + "/http-service", POLICY_APP, "hpa/http-service",
                                             "deployment/http-service", "service/http-service",
                                             "networkpolicy/client-to-http"])
        r.assert_retired(self.kube)

    def test_partial_policy_install_and_missing_policy_application(self):
        self.kube.application = None
        self.kube.claim = self.kube.volume = None
        self.kube.owners.clear()
        self.kube.policies[r.DB] = []
        r.retire(self.kube, PROJECT, LOCK)
        self.assertEqual(self.kube.changes, [POLICY_APP, "networkpolicy/client-to-http"])
        cluster = Cluster()
        cluster.policy_app = None
        r.retire(cluster, PROJECT, LOCK)
        self.assertNotIn(POLICY_APP, cluster.changes)
        r.assert_retired(cluster)

    def test_orphaned_service_needs_our_exact_tracking_id(self):
        for value in ("", "another:/Service:app-dev/orders", "orders:/Service:elsewhere/orders"):
            cluster = Cluster()
            cluster.application = None
            cluster.tracking["service/orders"] = value
            with self.assertRaisesRegex(SystemExit, "tracking ID"):
                r.retire(cluster, PROJECT, LOCK)
            self.assertFalse(cluster.changes)
        self.kube.application = None
        r.retire(self.kube, PROJECT, LOCK)
        self.assertIn("service/orders", self.kube.changes)

    def test_cancel_without_tty_or_correct_project(self):
        with patch("scripts.retire.sys.stdin.isatty", return_value=False), self.assertRaises(SystemExit):
            r.retire(self.kube, PROJECT, LOCK)
        with patch("builtins.input", return_value="other"), self.assertRaises(SystemExit):
            r.retire(self.kube, PROJECT, LOCK)
        self.assertFalse(self.kube.changes)

    def test_ownership_and_reclaim_checked_before_first_delete(self):
        for change in (
            lambda c: c.application["metadata"].update(finalizers=["resources-finalizer.argocd.argoproj.io"]),
            lambda c: c.application["spec"].update(project="other"),
            lambda c: c.application["metadata"].update(labels={}),
            lambda c: c.application["spec"]["source"].update(targetRevision="b" * 40),
            lambda c: c.application["spec"]["source"].update(path="deploy/other"),
            lambda c: c.application["spec"]["source"].update(kustomize={"images": ["different"]}),
            lambda c: c.policy_app["spec"]["source"].update(directory={"recurse": True}),
            lambda c: c.policy_app["metadata"].update(finalizers=["resources-finalizer.argocd.argoproj.io"]),
            lambda c: c.policy_app["metadata"].update(labels={}),
            lambda c: c.policy_app["spec"].update(project="delivery"),
            lambda c: c.policy_app["spec"]["destination"].update(namespace=r.DB),
            lambda c: c.policy_app["spec"]["source"].update(repoURL="another.git"),
            lambda c: c.policy_app["spec"]["source"].update(path="another-path"),
            lambda c: c.policy_app["spec"]["source"].update(path="deploy/platform/overlays/http-service"),
            lambda c: c.policies[r.DB][0]["metadata"].update(labels={}),
            lambda c: c.policies[r.APP][0]["metadata"].update(annotations={}),
            lambda c: c.policies[r.APP].append(policy(r.APP, "unrelated")),
            lambda c: c.volume["spec"].update(persistentVolumeReclaimPolicy="Retain"),
            lambda c: c.volume["spec"]["claimRef"].update(uid="previous"),
            lambda c: c.volume["metadata"].update(name="other"),
            lambda c: c.claim["metadata"].update(labels={}),
            lambda c: c.tracking.update({"hpa/orders": "other"}),
            lambda c: c.owners.update({(r.APP, "deployment/orders"): "other"}),
            lambda c: c.owners.update({(r.DB, "secret/postgres-server"): "other"}),
        ):
            cluster = Cluster()
            change(cluster)
            with self.assertRaises(SystemExit):
                r.retire(cluster, PROJECT, LOCK)
            self.assertFalse(cluster.changes)

    def test_active_pod_prevents_claim_deletion(self):
        self.kube.inventory[r.DB].append({"kind": "Pod", "metadata": {"name": "postgres-0"},
                                          "status": {"phase": "Running"}})
        with self.assertRaisesRegex(SystemExit, "postgres-0"):
            r.retire(self.kube, PROJECT, LOCK)
        self.assertTrue(self.kube.claim)
        self.assertTrue(self.kube.volume)

    def test_timeout_leaves_secrets_and_retries_volume_wait(self):
        self.kube.failure = True
        with self.assertRaises(subprocess.CalledProcessError):
            r.retire(self.kube, PROJECT, LOCK)
        self.assertFalse(self.kube.claim)
        self.assertEqual(len(self.kube.owners), 3)
        with self.assertRaisesRegex(SystemExit, "volume remains"):
            r.assert_retired(self.kube)
        self.kube.failure = False
        r.retire(self.kube, PROJECT, LOCK)
        self.assertFalse(self.kube.volume)
        self.assertFalse(self.kube.owners)

    def test_destroy_guard_before_install_and_partial_shutdown(self):
        with self.assertRaisesRegex(SystemExit, "Applications"):
            r.assert_retired(self.kube)
        self.kube.crd = False
        with self.assertRaisesRegex(SystemExit, "NetworkPolicy"):
            r.assert_retired(self.kube)
        self.kube.policies = {r.APP: [], r.DB: []}
        with self.assertRaisesRegex(SystemExit, "PersistentVolumeClaim"):
            r.assert_retired(self.kube)
        self.kube.volume = self.kube.claim = None
        pod = {"kind": "Pod", "metadata": {"name": "old"}, "status": {"phase": "Succeeded"}}
        self.kube.inventory[r.APP] = [pod]
        r.assert_retired(self.kube)
        for kind in ("HorizontalPodAutoscaler", "Pod", "Deployment", "Service", "Job", "ReplicaSet", "StatefulSet", "CronJob"):
            self.kube.inventory[r.DB] = [{"kind": kind, "metadata": {"name": "other"}}]
            with self.subTest(kind=kind), self.assertRaisesRegex(SystemExit, "other"):
                r.assert_retired(self.kube)
