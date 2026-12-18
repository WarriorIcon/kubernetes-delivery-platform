"""Offline contracts for the optional central Argo CD examples."""

from pathlib import Path
import unittest

import yaml


ROOT = Path(__file__).resolve().parents[1]
FLEET = ROOT / "examples/fleet"
REPO = "https://github.com/WarriorIcon/kubernetes-delivery-platform.git"


def platform_manifest(path):
    template = (FLEET / path).read_text()
    if template.count("REVIEWED_PLATFORM_COMMIT") != 1:
        raise AssertionError(f"Expected a platform commit placeholder in {path}.")
    return template.replace("REVIEWED_PLATFORM_COMMIT", "a" * 40)


class FleetTests(unittest.TestCase):
    def test_generator_requires_explicit_membership(self):
        spec = yaml.safe_load(platform_manifest("applicationset.yaml.in"))["spec"]
        self.assertTrue(spec["goTemplate"])
        self.assertEqual(spec["goTemplateOptions"], ["missingkey=error"])
        self.assertEqual(spec["generators"], [{"clusters": {"selector": {"matchLabels": {
            "argocd.argoproj.io/secret-type": "cluster",
            "kdp.example/environment": "dev",
            "kdp.example/hello-world": "enabled",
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
        generator = yaml.safe_load(platform_manifest("applicationset.yaml.in"))["spec"]
        child = yaml.safe_load(platform_manifest("app-of-apps/children/hello-world-dev-a.yaml.in"))
        self.assertEqual(child["kind"], "Application")
        self.assertNotIn("finalizers", child["metadata"])
        self.assertEqual(child["spec"]["destination"], project["destinations"][0])
        self.assertEqual(generator["template"]["spec"]["destination"],
                         {"server": "{{ .server }}", "namespace": "app-dev"})
        rendered = platform_manifest("applicationset.yaml.in").replace(
            "{{ .server }}", "https://dev-a.example.invalid").replace("{{ .nameNormalized }}", "dev-a")
        app = yaml.safe_load(rendered)["spec"]["template"]
        self.assertEqual(app["metadata"]["name"], child["metadata"]["name"])
        self.assertEqual(app["spec"], child["spec"])
        self.assertEqual(app["spec"]["project"], "fleet-http")
        self.assertIn("FailOnSharedResource=true", app["spec"]["syncPolicy"]["syncOptions"])
        source = app["spec"]["source"]
        self.assertEqual(source["repoURL"], REPO)
        self.assertEqual(source["targetRevision"], "a" * 40)
        self.assertTrue((ROOT / source["path"] / "Chart.yaml").is_file())
        self.assertEqual(source["path"], "helm/charts/http-application")
        self.assertEqual(source["helm"]["releaseName"], "hello-world")
        dev = ROOT / "applications/hello-world/dev"
        self.assertEqual([(ROOT / source["path"] / f).resolve() for f in source["helm"]["valueFiles"]],
                         [dev / "values.yaml", dev / "image.yaml"])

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
        self.assertEqual([f.name for f in path.iterdir()], ["hello-world-dev-a.yaml.in"])
