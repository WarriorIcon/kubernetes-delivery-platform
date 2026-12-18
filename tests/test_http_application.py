"""Render the standalone HTTP chart without an API server or container registry."""

import json
from pathlib import Path
import shutil
import subprocess
import unittest

import yaml


ROOT = Path(__file__).resolve().parents[1]
CHART = ROOT / "helm/charts/http-application"
NAME = "hello-world"
EXAMPLE = ROOT / "applications" / NAME / "dev"
CANDIDATE = ROOT / "examples/release-a-b" / NAME / "release-b.yaml"
IMAGE = "registry.example.org/team/orders@sha256:" + "b" * 64
SELECTOR = {"app.kubernetes.io/name": NAME}


def template(*args, name=NAME, namespace="app-dev", values=None):
    command = ["helm", "template", name, str(CHART), "--namespace", namespace, *args]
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


@unittest.skipUnless(shutil.which("helm"), "Helm is required to render the HTTP application")
class HTTPApplicationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.objects = render(values={"image": IMAGE})
        cls.deployment = cls.objects["Deployment"]["spec"]
        cls.pod = cls.deployment["template"]["spec"]
        cls.service = cls.objects["Service"]["spec"]

    def test_chart_requires_an_explicit_image(self):
        self.assertNotIn("image", yaml.safe_load((CHART / "values.yaml").read_text()))
        result = template()
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("image", result.stderr)

    @unittest.skipUnless(EXAMPLE.is_dir() and CANDIDATE.is_file(), "Optional HTTP example excluded")
    def test_release_b_only_switches_the_reviewed_image(self):
        files = ("-f", str(EXAMPLE / "values.yaml"), "-f", str(EXAMPLE / "image.yaml"))
        stable = render(*files)
        candidate = render(*files, "-f", str(CANDIDATE))
        [a] = stable["Deployment"]["spec"]["template"]["spec"]["containers"]
        [b] = candidate["Deployment"]["spec"]["template"]["spec"]["containers"]
        self.assertNotEqual(a["image"], b["image"])
        b["image"] = a["image"]
        self.assertEqual(candidate, stable)

    def test_ownership_internal_routing_and_rollout(self):
        self.assertFalse(yaml.safe_load((CHART / "Chart.yaml").read_text()).get("dependencies"))
        for obj in self.objects.values():
            meta = obj["metadata"]
            self.assertEqual((meta["name"], meta["namespace"]), (NAME, "app-dev"))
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
        spec = hpa["spec"]
        self.assertEqual((spec["minReplicas"], spec["maxReplicas"]), (2, 3))
        self.assertEqual(spec["metrics"], [{
            "type": "Resource",
            "resource": {"name": "cpu", "target": {"type": "Utilization", "averageUtilization": 70}},
        }])
        self.assertEqual(spec["behavior"]["scaleDown"], {
            "stabilizationWindowSeconds": 300,
            "policies": [{"type": "Pods", "value": 1, "periodSeconds": 60}],
        })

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
        custom = render(name="orders", namespace="other", values={
            "image": image, "containerPort": 9000, "runAsUser": 65532,
            "readinessPath": "/health/ready", "livenessPath": "/livez",
            "env": {"READ_ONLY": "true", "REGION": "west"},
            "resources": {"requests": {"cpu": "250m"}, "limits": {"memory": "384Mi"}},
        })
        for obj in custom.values():
            self.assertEqual(obj["metadata"]["namespace"], "other")
            self.assertEqual(obj["metadata"]["name"], "orders")
        selector = {"app.kubernetes.io/name": "orders"}
        self.assertEqual(custom["Service"]["spec"], {**self.service, "selector": selector})
        self.assertEqual(custom["HorizontalPodAutoscaler"]["spec"]["scaleTargetRef"]["name"], "orders")
        self.assertEqual(custom["Deployment"]["spec"]["selector"]["matchLabels"], selector)
        self.assertEqual(custom["Deployment"]["spec"]["template"]["metadata"]["labels"], selector)
        pod = custom["Deployment"]["spec"]["template"]["spec"]
        self.assertEqual(pod["securityContext"]["runAsUser"], 65532)
        self.assertEqual(pod["securityContext"]["runAsGroup"], 65532)
        [api] = pod["containers"]
        self.assertEqual(api["image"], image)
        self.assertEqual(api["env"], [{"name": "READ_ONLY", "value": "true"}, {"name": "REGION", "value": "west"}])
        self.assertEqual(api["resources"]["requests"], {"cpu": "250m", "memory": "128Mi"})
        self.assertEqual(api["resources"]["limits"], {"cpu": "500m", "memory": "384Mi"})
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
            "revision": ["bad/label"],
            "env": [{"FOO": True}, {"BAD-NAME": "text"}, {"POD_NAME": "duplicate"}],
            "secretFiles": [{"name": "application-db", "keys": ["../file"]},
                            {"name": "other", "keys": ["password"]},
                            {"name": "application-db", "keys": [], "mountPath": "/etc"}],
            "resources": [{"requests": {"cpu": "-1m"}}, {"limits": {"memory": "0Mi"}}],
            "extraContainers": [[]],
        }.items():
            for value in invalid:
                with self.subTest(key=key, value=value):
                    result = template(values={"image": IMAGE, key: value})
                    self.assertNotEqual(result.returncode, 0)
                    # Helm versions report invalid map keys at different JSON paths.
                    self.assertIn("schema", result.stderr.lower())

    def test_release_name_must_also_be_a_service_name(self):
        for name in ("1orders", "orders.api"):
            with self.subTest(name=name):
                self.assertNotEqual(template(name=name, values={"image": IMAGE}).returncode, 0)

    def test_requests_must_fit_limits_and_metadata_requires_a_revision(self):
        for values in ({"resources": {"limits": {"cpu": "50m"}}},
                       {"resources": {"requests": {"memory": "512Mi"}}},
                       {"podMetadata": True}):
            with self.subTest(values=values):
                self.assertNotEqual(template(values={"image": IMAGE, **values}).returncode, 0)
