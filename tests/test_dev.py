"""Exercise private preparation, handoffs and interactive shutdown with no cloud calls."""

import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import call, patch

from scripts import dev

REPO = Path(__file__).resolve().parents[1]
PROJECT = "atlas-k8s-delivery-dev"
BUCKET = "tfstate-dev-" + "a" * 24
ZONE = "us-central1-a"


class OperatorTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.run_dir = Path(tmp.name) / "dev/infra"
        self.live = self.run_dir / "live/dev"
        dev.prepare(REPO, self.run_dir)

    def test_private_copy(self):
        bootstrap = self.run_dir / "bootstrap/dev"
        self.assertFalse((bootstrap / "backend.tf").exists())
        self.assertTrue((bootstrap / "backend.tf.pending").is_file())
        self.assertTrue((bootstrap / "terraform.tfvars").is_file())
        self.assertFalse(list(self.run_dir.rglob("*.tfstate*")))
        self.assertFalse(list(self.run_dir.rglob(".terraform")))
        self.assertFalse(list(self.run_dir.rglob(".git")))
        for root in dev.ROOTS:
            lock = Path(root) / ".terraform.lock.hcl"
            self.assertEqual((REPO / "infra" / lock).read_bytes(), (self.run_dir / lock).read_bytes())
        for original in (REPO / "infra").rglob("*.tf"):
            if ".terraform" in original.parts or original == REPO / "infra/bootstrap/dev/backend.tf":
                continue
            self.assertEqual(original.read_bytes(), (self.run_dir / original.relative_to(REPO / "infra")).read_bytes())
        with self.assertRaises(SystemExit):
            dev.prepare(REPO, self.run_dir)

    def test_public_template_uses_placeholder_ids(self):
        template = (REPO / "infra/bootstrap/dev/terraform.tfvars.example").read_text()
        values = [line.partition("=") for line in template.splitlines()]
        # Avoid echoing the contents of a mistakenly edited template into CI logs.
        for key, expected in (
            ("project_id", '"example-k8s-delivery-dev"'),
            ("billing_account_id", '"000000-000000-000000"'),
        ):
            actual = [value.strip() for name, _, value in values if name.strip() == key]
            self.assertTrue(actual == [expected], f"Restore the public placeholder for {key}.")

    def test_backend_mismatch(self):
        terraform = self.live / "cluster/.terraform"
        terraform.mkdir()
        config = {"type": "gcs", "config": {"bucket": BUCKET, "prefix": "prod/cluster"}}
        (terraform / "terraform.tfstate").write_text(json.dumps({"backend": config}))
        with self.assertRaises(SystemExit):
            dev.check_backend(terraform.parent, BUCKET, "dev/cluster")

    @patch("scripts.dev.check_backend")
    @patch("scripts.dev.output")
    @patch("scripts.dev.subprocess.run")
    def test_handoffs_exclude_billing(self, run, output, check):
        email = "kdp-dev-gke-nodes@" + PROJECT + ".iam.gserviceaccount.com"
        output.side_effect = [email, ZONE]
        kubeconfig = self.run_dir.parent / "kubeconfig"
        kubeconfig.touch()
        expected = {
            "foundation": {},
            "cloud-run": {},
            "cluster": {"node_service_account": email},
            "platform": {"zone": ZONE, "kubeconfig_path": str(kubeconfig)},
        }
        for layer, extra in expected.items():
            dev.initialize(self.run_dir, layer, PROJECT, BUCKET)
            actual = (self.live / layer / "upstream.auto.tfvars.json").read_text()
            self.assertEqual(json.loads(actual), {"project_id": PROJECT, **extra})
        for args, _ in run.call_args_list:
            self.assertEqual(args[0][:2], ["terraform", "init"])
            self.assertIn("-backend-config=bucket=" + BUCKET, args[0])

    @patch("scripts.dev.check_backend")
    @patch("scripts.dev.output")
    @patch("scripts.dev.subprocess.run")
    def test_cloud_run_needs_no_gke_state_or_kubeconfig(self, run, output, check):
        dev.initialize(self.run_dir, "cloud-run", PROJECT, BUCKET)
        output.assert_not_called()
        root = self.live / "cloud-run"
        check.assert_called_once_with(root, BUCKET, "dev/cloud-run")
        run.assert_called_once_with(
            ["terraform", "init", "-input=false", "-lockfile=readonly", "-backend-config=bucket=" + BUCKET],
            cwd=root,
            check=True,
        )
        values = root / "upstream.auto.tfvars.json"
        self.assertEqual(json.loads(values.read_text()), {"project_id": PROJECT})
        with self.assertRaises(SystemExit):
            dev.initialize(self.run_dir, "cloud-run", "other-project", BUCKET)
        self.assertEqual(json.loads(values.read_text()), {"project_id": PROJECT})

    def test_independent_state_prefixes(self):
        for rel in dev.ROOTS:
            layer = "bootstrap" if rel == "bootstrap/dev" else Path(rel).name
            backend = REPO / "infra" / rel / "backend.tf"
            self.assertRegex(backend.read_text(), rf'prefix\s*=\s*"dev/{layer}"')

    @patch("scripts.dev.check_backend")
    @patch("scripts.dev.inputs", return_value={"project_id": PROJECT})
    @patch("scripts.dev.output")
    @patch("scripts.dev.sys.stdin.isatty", return_value=True)
    @patch("scripts.dev.subprocess.run")
    def test_down_stops_on_failure_or_cancel(self, run, tty, output, inputs, check):
        context = f"gke_{PROJECT}_{ZONE}_kdp-dev"
        output.side_effect = [ZONE, "kdp-dev", context] * 3
        for layer in ("platform", "cluster"):
            (self.live / layer / "upstream.auto.tfvars.json").write_text(json.dumps(inputs.return_value))
        with patch("builtins.input", return_value="wrong-project"), self.assertRaises(SystemExit):
            dev.down_gke(self.run_dir, PROJECT, BUCKET)
        run.assert_not_called()
        run.side_effect = subprocess.CalledProcessError(1, "terraform")
        with patch("builtins.input", return_value=PROJECT), self.assertRaises(subprocess.CalledProcessError):
            dev.down_gke(self.run_dir, PROJECT, BUCKET)
        run.assert_called_once_with(["terraform", "destroy"], cwd=self.live / "platform", check=True)
        run.reset_mock(side_effect=True)
        with patch("builtins.input", return_value=PROJECT):
            dev.down_gke(self.run_dir, PROJECT, BUCKET)
        self.assertEqual(run.call_args_list, [
            call(["terraform", "destroy"], cwd=self.live / layer, check=True)
            for layer in ("platform", "cluster")
        ])

    @patch("scripts.dev.sys.stdin.isatty", return_value=False)
    @patch("scripts.dev.subprocess.run")
    def test_down_rejects_noninteractive_use(self, run, tty):
        with self.assertRaises(SystemExit):
            dev.down_gke(self.run_dir, PROJECT, BUCKET)
        run.assert_not_called()

    def test_refuse_symlink_into_checkout(self):
        parent = self.run_dir.parent
        (parent / ".git").mkdir()
        alias = parent.parent / "link"
        alias.symlink_to(parent, target_is_directory=True)
        with self.assertRaises(SystemExit):
            dev.prepare(REPO, alias / "other")

    def private_environment(self):
        private = self.run_dir.parent
        config = private / "gcloud"
        config.mkdir()
        adc = config / "application_default_credentials.json"
        adc.write_text("{}")
        return {
            "CLOUDSDK_CONFIG": str(config),
            "GOOGLE_APPLICATION_CREDENTIALS": str(adc),
            "KUBECONFIG": str(private / "kubeconfig"),
        }

    def test_refuse_environment_overrides(self):
        environment = self.private_environment()
        for key in (
            "KUBE_HOST", "TF_VAR_project_id", "TF_CLI_ARGS_destroy", "TF_DATA_DIR", "TF_WORKSPACE",
            "TF_LOG", "TF_LOG_PATH", "TF_LOG_PROVIDER", "GOOGLE_CREDENTIALS", "GOOGLE_OAUTH_ACCESS_TOKEN",
            "GOOGLE_CLOUD_KEYFILE_JSON", "GCLOUD_KEYFILE_JSON", "GOOGLE_IMPERSONATE_SERVICE_ACCOUNT",
            "GOOGLE_BACKEND_CREDENTIALS", "GOOGLE_BACKEND_IMPERSONATE_SERVICE_ACCOUNT",
            "GOOGLE_BACKEND_STORAGE_CUSTOM_ENDPOINT", "GOOGLE_STORAGE_CUSTOM_ENDPOINT",
            "GOOGLE_CONTAINER_CUSTOM_ENDPOINT", "CLOUDSDK_AUTH_IMPERSONATE_SERVICE_ACCOUNT",
        ):
            with self.subTest(key=key), patch.dict("os.environ", {**environment, key: "unexpected"}, clear=True):
                with self.assertRaises(SystemExit):
                    dev.check_environment(self.run_dir.parent)

    def test_accept_private_operator_environment(self):
        with patch.dict("os.environ", self.private_environment(), clear=True):
            dev.check_environment(self.run_dir.parent)

    def test_require_private_credentials(self):
        environment = self.private_environment()
        for key in ("CLOUDSDK_CONFIG", "GOOGLE_APPLICATION_CREDENTIALS"):
            for value in (None, "/other/profile"):
                with self.subTest(key=key, value=value), patch.dict("os.environ", environment, clear=True):
                    if value is None:
                        del os.environ[key]
                    else:
                        os.environ[key] = value
                    with self.assertRaises(SystemExit):
                        dev.check_environment(self.run_dir.parent)

    def test_refuse_missing_or_empty_adc(self):
        environment = self.private_environment()
        adc = Path(environment["GOOGLE_APPLICATION_CREDENTIALS"])
        with patch.dict("os.environ", environment, clear=True):
            adc.write_text("")
            with self.assertRaises(SystemExit):
                dev.check_environment(self.run_dir.parent)
            adc.unlink()
            with self.assertRaises(SystemExit):
                dev.check_environment(self.run_dir.parent)

    @patch("scripts.dev.sys.stdin.isatty", return_value=True)
    @patch("scripts.dev.subprocess.run")
    def test_down_rejects_unreviewed_vars(self, run, tty):
        (self.live / "platform/zzz.auto.tfvars.json").write_text("{}")
        with self.assertRaises(SystemExit):
            dev.down_gke(self.run_dir, PROJECT, BUCKET)
        run.assert_not_called()
