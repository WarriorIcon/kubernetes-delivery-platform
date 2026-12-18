"""Verify the optional PostgreSQL-backed release and its in-cluster client offline."""

from contextlib import redirect_stdout
from email.message import Message
from importlib import import_module
import io
import json
from pathlib import Path
import subprocess
import unittest
from unittest.mock import call, patch

import yaml

ROOT = Path(__file__).resolve().parents[1]
EXAMPLE = ROOT / "applications/url-shortener/dev"
if not EXAMPLE.is_dir():
    raise unittest.SkipTest("Optional shortener example excluded")

client = import_module("applications.url-shortener.dev.probe.client")
PATH = "/r/aB0123-_cDeF"
API_TARGET = {"apiVersion": "apps/v1", "kind": "Deployment", "name": "url-shortener"}


class ShortenerTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        client_yaml = subprocess.check_output(["kubectl", "kustomize", str(EXAMPLE / "probe")])
        cls.probe = list(yaml.safe_load_all(client_yaml))
        chart = ROOT / "helm/charts/http-application"
        args = ["helm", "template", "url-shortener", str(chart), "-n", "app-dev",
                "-f", str(EXAMPLE / "values.yaml"), "-f", str(EXAMPLE / "image.yaml")]
        cls.releases = {"a": list(yaml.safe_load_all(subprocess.check_output(args)))}
        candidate = ROOT / "examples/release-a-b/url-shortener/release-b.yaml"
        if candidate.is_file():
            cls.releases["b"] = list(yaml.safe_load_all(subprocess.check_output(args + ["-f", str(candidate)])))

    def test_only_the_http_application_is_reconciled(self):
        for release in self.releases.values():
            self.assertCountEqual([obj["kind"] for obj in release], ["Deployment", "Service", "HorizontalPodAutoscaler"])
            for obj in release:
                self.assertEqual(obj["metadata"]["namespace"], "app-dev")
                self.assertEqual(obj["metadata"]["name"], API_TARGET["name"])
            hpa = next(o for o in release if o["kind"] == "HorizontalPodAutoscaler")
            self.assertEqual(hpa["spec"]["scaleTargetRef"], API_TARGET)

    def test_optional_vpa_is_recommendation_only(self):
        vpa = yaml.safe_load((EXAMPLE / "vpa.yaml").read_text())
        self.assertEqual(vpa["apiVersion"], "autoscaling.k8s.io/v1")
        self.assertEqual(vpa["kind"], "VerticalPodAutoscaler")
        self.assertEqual(vpa["metadata"]["namespace"], "app-dev")
        self.assertEqual(vpa["metadata"]["name"], API_TARGET["name"])
        self.assertEqual(vpa["metadata"]["labels"]["app.kubernetes.io/managed-by"], "kdp-bootstrap")
        self.assertEqual(vpa["spec"], {"targetRef": API_TARGET, "updatePolicy": {"updateMode": "Off"}})

    def test_release_contract_and_database_access(self):
        image = yaml.safe_load((EXAMPLE / "image.yaml").read_text())["image"]
        for phase, release in self.releases.items():
            template = next(o["spec"]["template"] for o in release if o["kind"] == "Deployment")
            self.assertEqual(template["metadata"]["labels"], {
                "app.kubernetes.io/name": "url-shortener", "app.kubernetes.io/version": f"release-{phase}",
            })
            pod = template["spec"]
            [api] = pod["containers"]
            self.assertEqual(api["name"], "url-shortener")
            self.assertEqual(api["image"], image)
            self.assertEqual(api["ports"], [{"name": "http", "containerPort": 8080}])
            self.assertEqual(api["livenessProbe"]["httpGet"]["path"], "/livez")
            self.assertEqual(api["readinessProbe"]["httpGet"]["path"], "/readyz")
            self.assertGreaterEqual(pod["terminationGracePeriodSeconds"] -
                                    api["lifecycle"]["preStop"]["sleep"]["seconds"], 25)
            env = {v["name"]: v.get("value", v.get("valueFrom")) for v in api["env"]}
            self.assertEqual(env["APP_REVISION"]["fieldRef"]["fieldPath"], "metadata.labels['app.kubernetes.io/version']")
            self.assertEqual(env["POD_NAME"]["fieldRef"]["fieldPath"], "metadata.name")
            expected = "https://example.com" + (",https://example.org" if phase == "b" else "")
            self.assertEqual(env["ALLOWED_ORIGINS"], expected)
            self.assertEqual(env["ALLOW_ANY_HTTP_DESTINATION"], "false")
            self.assertEqual(env["CACHE_ENABLED"], "false")
            self.assertEqual(env["DATABASE_HOST"], "postgres.data-dev.svc.cluster.local")
            self.assertEqual(env["DATABASE_NAME"], "url_shortener")
            self.assertEqual(env["DATABASE_USER"], "url_app")
            self.assertEqual(env["DATABASE_SSLMODE"], "verify-full")
            self.assertEqual(env["DATABASE_PASSWORD_FILE"], "/run/secrets/app_password")
            self.assertEqual(env["PGSSLROOTCERT"], "/run/secrets/ca.crt")
            [volume] = pod["volumes"]
            self.assertEqual(volume["secret"]["secretName"], "application-db")
            self.assertEqual(volume["secret"]["defaultMode"], 0o440)
            self.assertEqual(pod["securityContext"]["fsGroup"], pod["securityContext"]["runAsGroup"])
            self.assertEqual(api["volumeMounts"], [{"name": volume["name"], "mountPath": "/run/secrets", "readOnly": True}])
            self.assertEqual(volume["secret"]["items"], [{"key": k, "path": k} for k in ("app_password", "ca.crt")])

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
            self.assertEqual(obj["metadata"]["namespace"], "app-dev")
        probe = objects["Pod"]
        self.assertEqual(probe["metadata"]["name"], "probe")
        self.assertEqual(probe["metadata"]["labels"]["app.kubernetes.io/name"], "probe")
        self.assertRegex(probe["spec"]["containers"][0]["image"], r"@sha256:[a-f0-9]{64}$")
        self.assertEqual(probe["spec"]["volumes"][0]["configMap"]["name"], objects["ConfigMap"]["metadata"]["name"])
        self.assertEqual(objects["ConfigMap"]["data"]["client.py"], (EXAMPLE / "probe/client.py").read_text())
        self.assertEqual(client.SERVICE, "url-shortener.app-dev.svc.cluster.local")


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
