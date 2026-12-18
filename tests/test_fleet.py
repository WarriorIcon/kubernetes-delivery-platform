"""Offline contracts for the optional central Argo CD examples."""

from pathlib import Path
import unittest

import yaml


ROOT = Path(__file__).resolve().parents[1]
FLEET = ROOT / "examples/fleet"
REPO = "https://github.com/WarriorIcon/kubernetes-delivery-platform.git"


class FleetTests(unittest.TestCase):
    def test_generator_requires_explicit_membership(self):
        spec = yaml.safe_load((FLEET / "applicationset.yaml").read_text())["spec"]
        self.assertTrue(spec["goTemplate"])
        self.assertEqual(spec["goTemplateOptions"], ["missingkey=error"])
        self.assertEqual(spec["generators"], [{"clusters": {"selector": {"matchLabels": {
            "argocd.argoproj.io/secret-type": "cluster",
            "kdp.example/environment": "dev",
            "kdp.example/http-service": "enabled",
        }}}}])
        self.assertTrue(spec["syncPolicy"]["preserveResourcesOnDeletion"])
        self.assertNotIn("finalizers", spec["template"]["metadata"])

    def test_both_routes_render_the_same_scoped_workload(self):
        project = yaml.safe_load((FLEET / "project.yaml").read_text())["spec"]
        self.assertEqual(project["sourceRepos"], [REPO])
        self.assertEqual(project["clusterResourceBlacklist"], [{"group": "*", "kind": "*"}])
        self.assertEqual(project["namespaceResourceWhitelist"], [
            {"group": "apps", "kind": "Deployment"}, {"group": "", "kind": "Service"},
            {"group": "autoscaling", "kind": "HorizontalPodAutoscaler"},
        ])
        self.assertEqual(project["destinations"], [
            {"server": f"https://dev-{zone}.example.invalid", "namespace": "app-dev"}
            for zone in ("a", "b")
        ])
        generator = yaml.safe_load((FLEET / "applicationset.yaml").read_text())["spec"]
        child = yaml.safe_load((FLEET / "app-of-apps/children/http-dev-a.yaml").read_text())
        self.assertEqual(child["kind"], "Application")
        self.assertNotIn("finalizers", child["metadata"])
        self.assertEqual(child["spec"]["destination"], project["destinations"][0])
        self.assertEqual(generator["template"]["spec"]["destination"],
                         {"server": "{{ .server }}", "namespace": "app-dev"})
        rendered = (FLEET / "applicationset.yaml").read_text().replace(
            "{{ .server }}", "https://dev-a.example.invalid").replace("{{ .nameNormalized }}", "dev-a")
        app = yaml.safe_load(rendered)["spec"]["template"]
        self.assertEqual(app["metadata"]["name"], child["metadata"]["name"])
        self.assertEqual(app["spec"], child["spec"])
        self.assertEqual(app["spec"]["project"], "fleet-http")
        self.assertIn("FailOnSharedResource=true", app["spec"]["syncPolicy"]["syncOptions"])
        source = app["spec"]["source"]
        self.assertEqual(source["repoURL"], REPO)
        self.assertRegex(source["targetRevision"], r"^[0-9a-f]{40}$")
        self.assertEqual(source["path"], "deploy/charts/http-service")
        self.assertEqual(source["helm"]["releaseName"], "http-service")
        values, = source["helm"]["valueFiles"]
        self.assertEqual((ROOT / source["path"] / values).resolve(),
                         ROOT / "deploy/applications/http-service/values.yaml")

    def test_parent_only_manages_child_applications(self):
        template = (FLEET / "app-of-apps/root.yaml.in").read_text()
        repo = "https://example.invalid/platform/admin.git"
        rendered = template.replace("REVIEWED_ADMIN_REPOSITORY", repo).replace(
            "REVIEWED_ADMIN_COMMIT", "a" * 40)
        project, parent = yaml.safe_load_all(rendered)
        self.assertEqual(project["spec"]["sourceRepos"], [repo])
        self.assertEqual(project["spec"]["namespaceResourceWhitelist"],
                         [{"group": "argoproj.io", "kind": "Application"}])
        spec = parent["spec"]
        self.assertEqual(spec["project"], project["metadata"]["name"])
        self.assertEqual(spec["destination"],
                         {"server": "https://kubernetes.default.svc", "namespace": "argocd"})
        self.assertEqual(project["spec"]["destinations"], [spec["destination"]])
        self.assertNotIn("automated", spec["syncPolicy"])
        self.assertEqual(spec["source"]["repoURL"], repo)
        self.assertEqual(spec["source"]["targetRevision"], "a" * 40)
        path = ROOT / spec["source"]["path"]
        self.assertEqual([f.name for f in path.iterdir()], ["http-dev-a.yaml"])
