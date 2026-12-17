"""Render both Argo CD source paths and exercise the in-cluster client offline."""

from contextlib import redirect_stdout
from email.message import Message
import io
import json
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest
from unittest.mock import call, patch

import yaml

from deploy.probe import client


DEPLOY = Path(__file__).resolve().parents[1] / "deploy"
IMAGE = "ghcr.io/warrioricon/go-url-shortener"
DIGEST = "sha256:" + "a" * 64
PATH = "/r/aB0123-_cDeF"
API_TARGET = {"apiVersion": "apps/v1", "kind": "Deployment", "name": "url-shortener"}


def render(directory):
    manifest = subprocess.check_output(["kubectl", "kustomize", str(directory)])
    return list(yaml.safe_load_all(manifest))


class ShortenerTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.probe = render(DEPLOY / "probe")
        cls.releases = {}
        with tempfile.TemporaryDirectory() as temp:
            source = shutil.copytree(DEPLOY / "shortener", Path(temp) / "shortener")
            for phase in ("a", "b"):
                # Reproduce the Application's image substitution without changing the checkout.
                overlay = source / phase / "kustomization.yaml"
                config = yaml.safe_load(overlay.read_text())
                config["images"] = [{"name": "shortener.invalid/required-digest", "newName": IMAGE, "digest": DIGEST}]
                overlay.write_text(yaml.safe_dump(config))
                cls.releases[phase] = render(overlay.parent)

    def test_controller_writes_only_api_kinds_and_no_static_cluster_credential(self):
        cluster = yaml.safe_load(((DEPLOY / "argocd") / "cluster.yaml").read_text())
        self.assertEqual(cluster["stringData"], {
            "name": "in-cluster", "namespaces": "lab-dev", "clusterResources": "false",
            "server": "https://kubernetes.default.svc", "config": "{}",
        })
        roles, permissions = {}, {}
        for obj in yaml.safe_load_all(((DEPLOY / "argocd") / "access.yaml").read_text()):
            self.assertEqual(obj["metadata"]["namespace"], "lab-dev")
            if obj["kind"] == "Role":
                roles[obj["metadata"]["name"]] = obj["rules"]
                continue
            self.assertEqual(obj["kind"], "RoleBinding")
            self.assertEqual(obj["roleRef"]["kind"], "Role")
            for subject in obj["subjects"]:
                self.assertEqual((subject["kind"], subject["namespace"]), ("ServiceAccount", "argocd"))
                grants = permissions.setdefault(subject["name"], {})
                for rule in roles[obj["roleRef"]["name"]]:
                    for group in rule["apiGroups"]:
                        for resource in rule["resources"]:
                            grants.setdefault((group, resource), set()).update(rule["verbs"])
        read = {"get", "list", "watch"}
        reconcile = read | {"create", "update", "patch", "delete"}
        managed = {("apps", "deployments"), ("", "services"), ("autoscaling", "horizontalpodautoscalers")}
        visible = managed | {("", "pods"), ("", "events"), ("apps", "replicasets")}
        self.assertEqual(permissions, {
            "argocd-server": {res: read for res in visible},
            "argocd-application-controller": {res: reconcile if res in managed else read for res in visible},
        })

    def test_only_the_api_internal_service_and_hpa_are_reconciled(self):
        selector = {"app.kubernetes.io/name": "url-shortener"}
        for release in self.releases.values():
            self.assertCountEqual([obj["kind"] for obj in release], ["Deployment", "Service", "HorizontalPodAutoscaler"])
            for obj in release:
                self.assertEqual(obj["metadata"]["namespace"], "lab-dev")
                self.assertEqual(obj["metadata"]["name"], API_TARGET["name"])
                self.assertEqual(obj["metadata"]["labels"]["app.kubernetes.io/managed-by"], "argocd")
                self.assertNotIn("argocd.argoproj.io/sync-wave", obj["metadata"].get("annotations", {}))
                spec = obj["spec"]
                if obj["kind"] == "Service":
                    self.assertEqual(spec["type"], "ClusterIP")
                    self.assertEqual(spec["selector"], selector)
                    self.assertEqual(spec["ports"][0]["port"], 8080)
                    self.assertEqual(spec["ports"][0]["targetPort"], "http")
                elif obj["kind"] == "Deployment":
                    self.assertNotIn("replicas", spec)
                    self.assertEqual(spec["selector"]["matchLabels"], selector)
                    self.assertEqual(spec["strategy"]["rollingUpdate"], {"maxSurge": 1, "maxUnavailable": 0})
                    self.assertGreater(spec["minReadySeconds"], 0)

    def test_hpa_owns_replicas_and_stabilizes_scale_down_across_releases(self):
        for release in self.releases.values():
            hpa = next(o for o in release if o["kind"] == "HorizontalPodAutoscaler")
            self.assertEqual(hpa["apiVersion"], "autoscaling/v2")
            spec = hpa["spec"]
            self.assertEqual(spec["scaleTargetRef"], API_TARGET)
            self.assertEqual((spec["minReplicas"], spec["maxReplicas"]), (2, 3))
            self.assertEqual(spec["metrics"], [{
                "type": "Resource",
                "resource": {"name": "cpu", "target": {"type": "Utilization", "averageUtilization": 70}},
            }])
            self.assertEqual(spec["behavior"]["scaleDown"], {
                "stabilizationWindowSeconds": 300,
                "policies": [{"type": "Pods", "value": 1, "periodSeconds": 60}],
            })
            pod = next(o["spec"]["template"]["spec"] for o in release if o["kind"] == "Deployment")
            [api] = pod["containers"]
            self.assertEqual(api["resources"]["requests"], {"cpu": "100m", "memory": "128Mi"})

    def test_optional_vpa_is_recommendation_only(self):
        vpa = yaml.safe_load((DEPLOY / "recommendations/shortener-vpa.yaml").read_text())
        self.assertEqual(vpa["apiVersion"], "autoscaling.k8s.io/v1")
        self.assertEqual(vpa["kind"], "VerticalPodAutoscaler")
        self.assertEqual(vpa["metadata"]["namespace"], "lab-dev")
        self.assertEqual(vpa["metadata"]["name"], API_TARGET["name"])
        self.assertEqual(vpa["metadata"]["labels"]["app.kubernetes.io/managed-by"], "kdp-bootstrap")
        self.assertEqual(vpa["spec"], {"targetRef": API_TARGET, "updatePolicy": {"updateMode": "Off"}})

    def test_release_contract_and_database_access(self):
        for phase, release in self.releases.items():
            template = next(o["spec"]["template"] for o in release if o["kind"] == "Deployment")
            self.assertEqual(template["metadata"]["labels"], {
                "app.kubernetes.io/name": "url-shortener", "app.kubernetes.io/version": f"release-{phase}",
            })
            pod = template["spec"]
            [api] = pod["containers"]
            self.assertEqual(api["name"], "shortener")
            self.assertEqual(api["image"], IMAGE + "@" + DIGEST)
            self.assertEqual(api["ports"], [{"name": "http", "containerPort": 8080}])
            self.assertEqual(api["livenessProbe"]["httpGet"]["path"], "/livez")
            self.assertEqual(api["readinessProbe"]["httpGet"]["path"], "/readyz")
            self.assertGreaterEqual(pod["terminationGracePeriodSeconds"] -
                                    api["lifecycle"]["preStop"]["sleep"]["seconds"], 25)
            env = {v["name"]: v.get("value", v.get("valueFrom")) for v in api["env"]}
            self.assertEqual(env["APP_REVISION"]["fieldRef"]["fieldPath"], "metadata.labels['app.kubernetes.io/version']")
            expected = "https://example.com" + (",https://example.org" if phase == "b" else "")
            self.assertEqual(env["ALLOWED_ORIGINS"], expected)
            self.assertEqual(env["ALLOW_ANY_HTTP_DESTINATION"], "false")
            self.assertEqual(env["CACHE_ENABLED"], "false")
            self.assertEqual(env["DATABASE_HOST"], "postgres.lab-dev-db.svc.cluster.local")
            self.assertEqual(env["DATABASE_SSLMODE"], "verify-full")
            self.assertEqual(env["DATABASE_PASSWORD_FILE"], "/run/secrets/app_password")
            self.assertEqual(env["PGSSLROOTCERT"], "/run/secrets/ca.crt")
            [volume] = pod["volumes"]
            self.assertEqual(volume["secret"]["secretName"], "shortener-db")
            self.assertEqual({i["key"] for i in volume["secret"]["items"]}, {"app_password", "ca.crt"})

    def test_restricted_pods_have_requests_and_no_api_token(self):
        templates = [o["spec"]["template"] for r in self.releases.values() for o in r if o["kind"] == "Deployment"]
        for obj in templates + [o for o in self.probe if o["kind"] == "Pod"]:
            pod = obj["spec"]
            self.assertEqual(pod["serviceAccountName"], "runtime")
            self.assertIs(pod["automountServiceAccountToken"], False)
            self.assertIs(pod["securityContext"]["runAsNonRoot"], True)
            self.assertEqual(pod["securityContext"]["seccompProfile"]["type"], "RuntimeDefault")
            [container] = pod["containers"]
            context = container["securityContext"]
            self.assertIs(context["allowPrivilegeEscalation"], False)
            self.assertIs(context["readOnlyRootFilesystem"], True)
            self.assertEqual(context["capabilities"]["drop"], ["ALL"])
            self.assertEqual(set(container["resources"]["requests"]), {"cpu", "memory"})

    def test_probe_is_separate_and_uses_the_allowed_network_label(self):
        self.assertCountEqual([o["kind"] for o in self.probe], ["Pod", "ConfigMap"])
        objects = {o["kind"]: o for o in self.probe}
        for obj in self.probe:
            self.assertEqual(obj["metadata"]["namespace"], "lab-dev")
        probe = objects["Pod"]
        self.assertEqual(probe["metadata"]["name"], "probe")
        self.assertEqual(probe["metadata"]["labels"]["app.kubernetes.io/name"], "probe")
        self.assertRegex(probe["spec"]["containers"][0]["image"], r"@sha256:[a-f0-9]{64}$")
        self.assertEqual(probe["spec"]["volumes"][0]["configMap"]["name"], objects["ConfigMap"]["metadata"]["name"])
        self.assertEqual(objects["ConfigMap"]["data"]["client.py"], (DEPLOY / "probe/client.py").read_text())


class ClientTests(unittest.TestCase):
    @patch.object(client, "HTTPConnection")
    def test_one_request_per_redirect_with_no_follow(self, connection):
        response = connection.return_value.getresponse.return_value
        response.status = 307
        response.headers = Message()
        response.headers["Location"] = client.ORIGINAL
        response.headers["X-Lookup-Source"] = "postgres"
        client.verify(PATH)
        connection.return_value.request.assert_called_once_with("GET", PATH)
        connection.return_value.close.assert_called_once()
        response.headers["Location"] = "https://example.org/other"
        with self.assertRaisesRegex(client.Failure, "incorrect_location"):
            client.verify(PATH)

    @patch.object(client, "verify")
    @patch.object(client, "request")
    def test_seed_and_rollback_preserve_the_same_link(self, request, verify):
        def created(path, url):
            return 201, {}, json.dumps({"code": path[3:], "redirect_path": path, "url": url})

        feature_path = "/r/0123456789ab"
        request.side_effect = [created(PATH, client.ORIGINAL), (422, {}, b""),
                               created(feature_path, client.FEATURE), (422, {}, b"")]
        with redirect_stdout(io.StringIO()):
            initial = client.create(client.ORIGINAL, 201)
            for phase in ("a", "b", "a"):
                client.check(initial, phase)
        self.assertEqual(verify.call_args_list, [
            call(PATH, client.ORIGINAL), call(PATH), call(PATH), call(feature_path, client.FEATURE), call(PATH)
        ])
        self.assertEqual(request.call_args_list, [
            call("/links", client.ORIGINAL), *[call("/links", client.FEATURE)] * 3,
        ])

    @patch.object(client, "time")
    @patch.object(client, "verify")
    def test_watch_counts_transient_failure_even_after_recovery(self, verify, clock):
        now = 0

        def advance(delay):
            nonlocal now
            now += delay

        clock.monotonic.side_effect = lambda: now
        clock.sleep.side_effect = advance
        verify.side_effect = [None, client.Failure("redirect_http_503"), None, None, None]
        with redirect_stdout(io.StringIO()) as output:
            self.assertEqual(client.watch(PATH, 1), 1)
        summary = json.loads(output.getvalue())
        self.assertEqual(summary["requests"], 5)
        self.assertEqual(summary["failures"], 1)
        self.assertEqual(summary["reasons"], {"redirect_http_503": 1})
        self.assertTrue(summary["final"])
        self.assertEqual(verify.call_args_list, [call(PATH)] * 5)
