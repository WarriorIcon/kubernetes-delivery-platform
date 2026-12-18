"""Render the parent locally and verify which children it can register."""

from pathlib import Path
import subprocess
import unittest

import yaml

from scripts.release import root_source


ARGO = Path(__file__).resolve().parents[1] / "deploy/argocd"


def inputs(name="http-service"):
    network = yaml.safe_load((ARGO / "network-application.yaml").read_text())
    app = yaml.safe_load((ARGO / "application.yaml").read_text())
    for obj in network, app:
        obj["spec"]["source"]["targetRevision"] = "a" * 40
    network["spec"]["source"]["path"] = f"deploy/kubernetes-baseline/network-policies/overlays/{name}"
    app["metadata"].update(name=name, labels={"app.kubernetes.io/managed-by": "kdp-bootstrap"})
    app["spec"]["source"]["helm"]["valueFiles"] = [f"../../applications/{name}/values.yaml"]
    return {"network": network, "workload": app}


def render(values):
    return subprocess.run(
        ["helm", "template", "kdp-root", str(ARGO / "root"), "-n", "argocd", "-f", "-"],
        input=yaml.safe_dump(values), capture_output=True, text=True, timeout=20,
    )


class RootChartTests(unittest.TestCase):
    def test_parent_project_only_allows_local_applications(self):
        project = yaml.safe_load((ARGO / "root-project.yaml").read_text())
        self.assertEqual(project["metadata"], {"name": "platform-root", "namespace": "argocd"})
        spec = project["spec"]
        self.assertEqual(spec["sourceRepos"], [inputs()["network"]["spec"]["source"]["repoURL"]])
        self.assertEqual(spec["destinations"], [
            {"server": "https://kubernetes.default.svc", "namespace": "argocd"},
        ])
        self.assertEqual(spec["clusterResourceWhitelist"], [])
        self.assertEqual(spec["namespaceResourceWhitelist"], [{"group": "argoproj.io", "kind": "Application"}])

    def test_prepared_release_renders_without_rewriting_the_children(self):
        for name in ("http-service", "url-shortener"):
            lock = {"repo": "https://github.com/example/project.git", "revision": "a" * 40,
                    "workload": name, "candidate": "pinned"}
            for phase in ("network", "a", "b"):
                children = root_source(lock, phase)["helm"]["valuesObject"]
                result = render(children)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(list(yaml.safe_load_all(result.stdout)), list(children.values()))

    def test_network_first_then_exact_release(self):
        for name in ("http-service", "url-shortener", "orders"):
            values = inputs(name)
            for phase in ("network", "a", "b"):
                with self.subTest(name=name, phase=phase):
                    if phase == "b":
                        files = values["workload"]["spec"]["source"]["helm"]["valueFiles"]
                        files.append(f"../../applications/{name}/release-b.yaml")
                    supplied = {"network": values["network"]} if phase == "network" else values
                    result = render(supplied)
                    self.assertEqual(result.returncode, 0, result.stderr)
                    self.assertEqual(list(yaml.safe_load_all(result.stdout)), list(supplied.values()))

    def test_unapproved_children_and_overrides_fail_closed(self):
        for key, value in (
            ("extra", {}), ("network", None), ("network.spec.source.targetRevision", "main"),
            ("workload.kind", "AppProject"), ("network.metadata.name", "kdp-root"),
            ("network.metadata.finalizers", ["resources-finalizer.argocd.argoproj.io"]),
            ("workload.metadata.namespace", "app-dev"), ("network.spec.project", "default"),
            ("workload.spec.destination.namespace", "argocd"), ("workload.spec.sources", []),
            ("workload.spec.source.repoURL", "https://github.com/example/other.git"),
            ("workload.spec.source.helm.valueFiles", ["../../applications/other/values.yaml"]),
            ("workload.spec.source.helm.values", "unsafe: true"), ("workload.spec.syncPolicy.automated.prune", True),
        ):
            with self.subTest(key=key):
                values = inputs()
                target = values
                *path, field = key.split(".")
                for element in path:
                    target = target[element]
                target[field] = value
                self.assertNotEqual(render(values).returncode, 0)
