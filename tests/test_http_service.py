"""Render the standalone HTTP chart without an API server or container registry."""

import json
from pathlib import Path
import shutil
import subprocess
import unittest

import yaml


ROOT = Path(__file__).resolve().parents[1]
CHART = ROOT / "deploy/http-service"
NAME = "http-service"
SELECTOR = {"app.kubernetes.io/name": NAME}


def template(*args, namespace="lab-dev", values=None):
    command = ["helm", "template", NAME, str(CHART), "--namespace", namespace, *args]
    if values is not None:
        command.extend(["--values", "-"])
    return subprocess.run(command, text=True, capture_output=True,
                          input=json.dumps(values) if values is not None else None)


def render(*args, **kwargs):
    result = template(*args, **kwargs)
    if result.returncode:
        raise AssertionError(result.stderr)
    resources = list(yaml.safe_load_all(result.stdout))
    if len(resources) != 3 or {obj["kind"] for obj in resources} != {
        "Deployment", "Service", "HorizontalPodAutoscaler"
    }:
        raise AssertionError("Expected one Deployment, one Service and one HPA")
    return {obj["kind"]: obj for obj in resources}


@unittest.skipUnless(shutil.which("helm"), "Helm is required to render the HTTP service")
class HTTPServiceTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.objects = render()
        cls.deployment = cls.objects["Deployment"]["spec"]
        cls.pod = cls.deployment["template"]["spec"]
        cls.service = cls.objects["Service"]["spec"]

    def test_release_b_only_switches_the_reviewed_image(self):
        values = yaml.safe_load((CHART / "values.yaml").read_text())
        images = {"stable": values["image"], "candidate": yaml.safe_load((CHART / "release-b.yaml").read_text())["image"]}
        for image in images.values():
            self.assertRegex(image, r"@sha256:[0-9a-f]{64}$")
        self.assertNotEqual(images["stable"], images["candidate"])
        override = CHART / "release-b.yaml"
        self.assertEqual(yaml.safe_load(override.read_text()), {"image": images["candidate"]})
        candidate = render("--values", str(override))
        [container] = candidate["Deployment"]["spec"]["template"]["spec"]["containers"]
        self.assertEqual(container["image"], images["candidate"])
        container["image"] = images["stable"]
        self.assertEqual(candidate, self.objects)

    def test_ownership_internal_routing_and_rollout(self):
        self.assertFalse(yaml.safe_load((CHART / "Chart.yaml").read_text()).get("dependencies"))
        for obj in self.objects.values():
            meta = obj["metadata"]
            self.assertEqual((meta["name"], meta["namespace"]), (NAME, "lab-dev"))
            self.assertEqual(meta["labels"], {**SELECTOR, "app.kubernetes.io/managed-by": "argocd"})
            self.assertNotIn("helm.sh/hook", meta.get("annotations", {}))
        self.assertEqual(self.deployment["template"]["metadata"]["labels"], SELECTOR)
        self.assertEqual(self.deployment["selector"]["matchLabels"], SELECTOR)
        self.assertNotIn("replicas", self.deployment)
        self.assertEqual(self.deployment["strategy"]["rollingUpdate"], {"maxSurge": 1, "maxUnavailable": 0})
        self.assertGreater(self.deployment["minReadySeconds"], 0)
        self.assertEqual(self.service["type"], "ClusterIP")
        self.assertEqual(self.service["selector"], SELECTOR)
        [port] = self.service["ports"]
        self.assertEqual((port["port"], port["targetPort"]), (8080, "http"))
        hpa = self.objects["HorizontalPodAutoscaler"]
        self.assertEqual(hpa["apiVersion"], "autoscaling/v2")
        # Keep the CPU threshold, replica bounds and downscale protections in sync.
        expected = yaml.safe_load((ROOT / "deploy/shortener/base/hpa.yaml").read_text())["spec"]
        expected["scaleTargetRef"]["name"] = NAME
        self.assertEqual(hpa["spec"], expected)

    def test_restricted_pod_has_no_database_or_credentials(self):
        values = yaml.safe_load((CHART / "values.yaml").read_text())
        self.assertEqual(self.pod["serviceAccountName"], "runtime")
        self.assertIs(self.pod["automountServiceAccountToken"], False)
        self.assertIs(self.pod["enableServiceLinks"], False)
        self.assertEqual(self.pod["securityContext"], {
            "runAsNonRoot": True, "runAsUser": values["runAsUser"], "runAsGroup": values["runAsUser"],
            "seccompProfile": {"type": "RuntimeDefault"},
        })
        for key in ("volumes", "initContainers", "imagePullSecrets", "hostNetwork", "hostPID", "hostIPC"):
            self.assertNotIn(key, self.pod)
        [api] = self.pod["containers"]
        self.assertEqual(api["name"], NAME)
        self.assertEqual(api["securityContext"], {
            "allowPrivilegeEscalation": False, "privileged": False, "readOnlyRootFilesystem": True,
            "capabilities": {"drop": ["ALL"]},
        })
        self.assertEqual(api["resources"]["requests"], {"cpu": "100m", "memory": "128Mi"})
        self.assertEqual(api["ports"], [{"name": "http", "containerPort": values["containerPort"]}])
        for key in ("volumeMounts", "env", "envFrom"):
            self.assertNotIn(key, api)
        for probe in ("startupProbe", "readinessProbe", "livenessProbe"):
            path = values["readinessPath" if probe == "readinessProbe" else "livenessPath"]
            self.assertEqual(api[probe]["httpGet"], {"path": path, "port": "http"})

    def test_custom_non_root_service_uses_the_same_client_port(self):
        image = "registry.example.org:5000/team/my_api@sha256:" + "a" * 64
        custom = render(namespace="other", values={
            "image": image, "containerPort": 9000, "runAsUser": 65532,
            "readinessPath": "/health/ready", "livenessPath": "/livez",
        })
        for obj in custom.values():
            self.assertEqual(obj["metadata"]["namespace"], "other")
        self.assertEqual(custom["Service"]["spec"], self.service)
        pod = custom["Deployment"]["spec"]["template"]["spec"]
        self.assertEqual(pod["securityContext"]["runAsUser"], 65532)
        self.assertEqual(pod["securityContext"]["runAsGroup"], 65532)
        [api] = pod["containers"]
        self.assertEqual(api["image"], image)
        self.assertEqual(api["ports"], [{"name": "http", "containerPort": 9000}])
        self.assertEqual(api["readinessProbe"]["httpGet"]["path"], "/health/ready")
        for probe in ("startupProbe", "livenessProbe"):
            self.assertEqual(api[probe]["httpGet"]["path"], "/livez")

    def test_invalid_overrides_fail_at_render_time(self):
        for key, invalid in {
            "image": [None, "app:latest", "app@sha256:abcd", "app@sha256:" + "z" * 64,
                      "app:latest@sha256:" + "a" * 64, "app\nprivileged: true"],
            "containerPort": [80, 65536, "8080", 8080.5],
            "runAsUser": [0, -1, "root"],
            "livenessPath": ["http://other/", "/{{ .Release.Name }}"],
            "readinessPath": ["readyz", "/\nprivileged: true"],
            "extraContainers": [[]],
        }.items():
            for value in invalid:
                with self.subTest(key=key, value=value):
                    result = template(values={key: value})
                    self.assertNotEqual(result.returncode, 0)
                    self.assertIn(key, result.stderr)
