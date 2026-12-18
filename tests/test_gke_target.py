"""Exercise GKE target checks without contacting a cluster or Google Cloud."""

import json
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from scripts.gke_target import verify_target


PROJECT = "example-dev-000001"
ZONE = "us-central1-b"
NAME = "kdp-dev"
CONTEXT = f"gke_{PROJECT}_{ZONE}_{NAME}"
HOST = "gke-example.us-central1-b.gke.goog"
SERVER = "https://" + HOST


def state(host=HOST, location=ZONE):
    cluster = {"address": "module.gke.google_container_cluster.this", "values": {
        "name": NAME, "project": PROJECT, "location": location,
        "control_plane_endpoints_config": [{"dns_endpoint_config": [{"endpoint": host}]}],
    }}
    return json.dumps({"values": {"root_module": {"child_modules": [{"resources": [cluster]}]}}})


class GkeTargetTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.path = Path(directory.name) / "kubeconfig"
        self.path.touch()
        self.config = {
            "current-context": "other",
            "contexts": [
                {"name": "other", "context": {"cluster": "unrelated"}},
                {"name": CONTEXT, "context": {"cluster": "dev"}},
            ],
            "clusters": [
                {"name": "unrelated", "cluster": {"server": "https://unrelated.invalid"}},
                {"name": "dev", "cluster": {"server": SERVER}},
            ],
        }
        patcher = patch("scripts.gke_target.subprocess.check_output")
        self.read = patcher.start()
        self.addCleanup(patcher.stop)

    def verify(self, host=HOST):
        self.read.side_effect = [json.dumps(self.config), host + "\n", state()]
        return verify_target(self.path, PROJECT, ZONE, NAME, "cluster")

    def test_use_named_context_and_query_the_exact_cluster(self):
        self.assertEqual(self.verify(), SERVER)
        first, second, third = self.read.call_args_list
        self.assertEqual(third.args[0], ["terraform", "-chdir=cluster", "show", "-json"])
        self.assertEqual(first.args[0], [
            "kubectl", "config", "view", f"--kubeconfig={self.path}", "-o", "json",
        ])
        self.assertEqual(second.args[0], [
            "gcloud", "container", "clusters", "describe", NAME,
            f"--project={PROJECT}", f"--location={ZONE}",
            "--format=value(controlPlaneEndpointsConfig.dnsEndpointConfig.endpoint)",
        ])
        for invocation in (first, second):
            self.assertEqual(invocation.kwargs["stderr"], subprocess.DEVNULL)
        # The same name can identify a replacement cluster on the next operation.
        with self.assertRaisesRegex(SystemExit, "differs"):
            self.verify("replacement.us-central1-b.gke.goog")

    def test_regional_context_is_bound_to_gke_location(self):
        self.config["contexts"][1]["name"] = f"gke_{PROJECT}_us-central1_{NAME}"
        host = "gke-example.us-central1.gke.goog"
        self.config["clusters"][1]["cluster"]["server"] = "https://" + host
        self.read.side_effect = [json.dumps(self.config), host, state(host, "us-central1")]
        self.assertEqual(verify_target(self.path, PROJECT, "us-central1", NAME, "cluster"), "https://" + host)
        self.assertIn("--location=us-central1", self.read.call_args_list[1].args[0])
        for invalid in ("us-central1/a", "", "us-central1--a", "us-central1-a-"):
            with self.assertRaises(SystemExit):
                verify_target(self.path, PROJECT, invalid, NAME, "cluster")

    def test_reject_replacement_even_when_kubeconfig_and_cloud_agree(self):
        for saved in (state("old-cluster.gke.goog"), state(location="us-west1"), "{}", "private"):
            self.read.side_effect = [json.dumps(self.config), HOST, saved]
            with self.assertRaisesRegex(SystemExit, "Terraform state"):
                verify_target(self.path, PROJECT, ZONE, NAME, "cluster")

    def test_reject_remapped_context_even_when_its_name_matches(self):
        self.config["contexts"][1]["context"]["cluster"] = "unrelated"
        with self.assertRaisesRegex(SystemExit, "differs"):
            self.verify()

    def test_reject_missing_or_ambiguous_target(self):
        for key in ("contexts", "clusters"):
            original = self.config[key]
            for entries in (None, original[:1], original + original[1:]):
                with self.subTest(key=key, entries=entries), self.assertRaises(SystemExit):
                    self.config[key] = entries
                    self.verify()
            self.config[key] = original

    def test_require_exact_https_server(self):
        for server in (None, "http://" + HOST, SERVER + "/proxy", SERVER + ".invalid", SERVER + "@example.invalid"):
            with self.subTest(server=server), self.assertRaises(SystemExit):
                self.config["clusters"][1]["cluster"]["server"] = server
                self.verify()

    def test_reject_missing_or_malformed_gke_host_even_if_kubeconfig_agrees(self):
        for host in ("", "127.0.0.1", "unrelated.invalid", "a..gke.goog", SERVER, HOST + "\n" + HOST):
            with self.subTest(host=host), self.assertRaisesRegex(SystemExit, "valid DNS"):
                self.config["clusters"][1]["cluster"]["server"] = "https://" + host
                self.verify(host)

    def test_reject_transport_overrides(self):
        for key in ("proxy-url", "tls-server-name", "certificate-authority", "certificate-authority-data",
                    "insecure-skip-tls-verify"):
            with self.subTest(key=key), self.assertRaisesRegex(SystemExit, "TLS or proxy"):
                value = True if key == "insecure-skip-tls-verify" else "unexpected"
                self.config["clusters"][1]["cluster"] = {"server": SERVER, key: value}
                self.verify()

    def test_stop_before_commands_for_wrong_cluster_or_missing_file(self):
        for path, name in ((self.path, "other"), (self.path.with_name("missing"), NAME)):
            with self.subTest(name=name), self.assertRaises(SystemExit):
                verify_target(path, PROJECT, ZONE, name, "cluster")
        self.read.assert_not_called()

    def test_hide_command_errors_and_invalid_json(self):
        failure = subprocess.CalledProcessError(1, ["example"], stderr="private diagnostic")
        for responses in ([failure], ["private diagnostic"], [json.dumps(self.config), failure]):
            self.read.side_effect = responses
            with self.assertRaises(SystemExit) as error:
                verify_target(self.path, PROJECT, ZONE, NAME, "cluster")
            self.assertNotIn("private diagnostic", str(error.exception))
