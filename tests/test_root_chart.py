"""Exercise the installed App of Apps chart with the same inputs used by Make."""

from contextlib import redirect_stdout
from io import StringIO
import json
from pathlib import Path
import subprocess
import unittest
from unittest.mock import patch

import yaml

from scripts import release


ROOT = Path(__file__).resolve().parents[1]
ARGO = ROOT / "deploy/argocd"
LOCK = {"repo": "https://github.com/example/services.git", "revision": "a" * 40,
        "workload": "url-shortener", "candidate": "pinned", "additional": {"http-service": "example"}}


def tree(phase, lock=LOCK):
    return {o["metadata"]["name"]: o for o in release.children(release.root_source(lock, phase))}


class RootChartTests(unittest.TestCase):
    def test_parent_project_only_allows_local_applications_by_default(self):
        spec = yaml.safe_load((ARGO / "root-project.yaml").read_text())["spec"]
        self.assertEqual(spec["destinations"], [
            {"server": "https://kubernetes.default.svc", "namespace": "argocd"},
        ])
        self.assertEqual(spec["clusterResourceWhitelist"], [])
        self.assertEqual(spec["namespaceResourceWhitelist"], [{"group": "argoproj.io", "kind": "Application"}])

    def test_network_first_then_independent_releases(self):
        policies = tree("network")
        self.assertEqual(set(policies), {"network-policy", "net-http-service"})
        self.assertEqual(policies["net-http-service"]["spec"]["source"]["kustomize"], {"namePrefix": "http-service-"})
        a, b = tree("a"), tree("b")
        self.assertEqual(set(a), {*policies, "url-shortener", "http-service"})
        for name, obj in a.items():
            spec = obj["spec"]
            self.assertEqual(spec["destination"], {"namespace": "app-dev", "server": "https://kubernetes.default.svc"})
            self.assertEqual(spec["source"]["targetRevision"], LOCK["revision"])
            self.assertEqual(spec["source"]["repoURL"], LOCK["repo"])
            self.assertEqual(spec["project"], "platform-network" if name in policies else "delivery")
            self.assertEqual(spec["syncPolicy"]["automated"], {"selfHeal": True, "prune": False})
            if name != "url-shortener":
                self.assertEqual(obj, b[name])
        self.assertEqual(b["url-shortener"]["spec"]["source"]["helm"]["valueFiles"], [
            "../../applications/url-shortener/values.yaml", "../../applications/url-shortener/release-b.yaml"])

    def test_unapproved_children_and_overrides_fail_closed(self):
        inputs = release.root_source(LOCK, "a")["helm"]["valuesObject"]
        for change in ({"extra": {}}, {"primary": "kdp-root"}, {"primary": "net-http-service"},
                       {"revision": "main"}, {"primary": "dev-image"}, {"additional": ["../other"]},
                       {"repository": "https://example.invalid/source"}, {"phase": "bad"},
                       {"additional": ["url-shortener"]}, {"additional": ["other", "other"]},
                       {"phase": "b", "imageRepository": "ghcr.io/demo/orders"}):
            with self.subTest(change=change):
                result = subprocess.run(["helm", "template", "kdp-root", str(ARGO / "root"), "-n", "argocd", "-f", "-"],
                                        input=json.dumps(inputs | change), capture_output=True, text=True)
                self.assertNotEqual(result.returncode, 0)

    def test_generator_can_only_change_the_primary_image(self):
        lock = dict(LOCK, tracked=True, image="ghcr.io/example/orders@sha256:" + "b" * 64, candidate=None)
        items = tree("a", lock)
        self.assertEqual(set(items), {"network-policy", "net-http-service", "http-service", "dev-image"})
        spec = items["dev-image"]["spec"]
        self.assertEqual(spec["generators"], [{"git": {"repoURL": LOCK["repo"], "revision": "main", "files": [
            {"path": "deploy/applications/url-shortener/dev-image.yaml"}]}}])
        self.assertTrue(spec["syncPolicy"]["preserveResourcesOnDeletion"])
        self.assertEqual(spec["template"]["spec"]["project"], "delivery")
        self.assertEqual(spec["template"]["spec"]["source"]["targetRevision"], LOCK["revision"])
        with self.assertRaises(SystemExit):
            tree("b", lock)

    @unittest.skipUnless(all((ROOT / "deploy/applications" / app).is_dir()
                             for app in ("url-shortener", "http-service")), "Optional example pair excluded")
    def test_preview_checks_both_releases_and_total_capacity(self):
        original = subprocess.check_output
        def rendered(cmd, **kwargs):
            body = original(cmd, **kwargs)
            if cmd[0] == "helm" and (fail == "both" or fail in cmd[-1]):
                return body.replace("cpu: 100m", "cpu: " + ("200m" if fail == "both" else "1000m"))
            return body
        with redirect_stdout(StringIO()), patch("scripts.release.subprocess.check_output", side_effect=rendered):
            fail = "none"
            release.preview(ROOT / "infra", LOCK)
            for fail in ("values.yaml", "release-b.yaml", "both"):
                with self.subTest(phase=fail), self.assertRaisesRegex(SystemExit, "Quota allows"):
                    release.preview(ROOT / "infra", LOCK)
