"""Exercise Terraform initialization, private inputs and saved plan checks offline."""

import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from scripts import dev, prepare_dev

REPO = Path(__file__).resolve().parents[1]
PROJECT = "atlas-k8s-delivery-dev"
BUCKET = "tfstate-dev-" + "a" * 24
ZONE = "us-central1-b"
GKE = {"zone": ZONE, "machine_type": "e2-standard-4", "node_count": 1}
SERVER = "https://dev.example.gke.goog"


class OperatorTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.run_dir = Path(tmp.name) / "dev/infra"
        self.live = self.run_dir / "live/dev"
        for rel in prepare_dev.ROOTS:
            (self.run_dir / rel).mkdir(parents=True)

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
    @patch("scripts.dev.placement", return_value=GKE)
    @patch("scripts.dev.verify_target", return_value=SERVER)
    def test_handoffs_exclude_billing(self, target, placement, run, output, check):
        email = "kdp-dev-gke-nodes@" + PROJECT + ".iam.gserviceaccount.com"
        output.side_effect = [email, ZONE, "kdp-dev"]
        kubeconfig = self.run_dir.parent / "kubeconfig"
        kubeconfig.touch()
        expected = {
            "foundation": {},
            "cloud-run": {},
            "cluster": {"node_service_account": email, **GKE},
            "platform": {"zone": ZONE, "kubeconfig_path": str(kubeconfig), "cluster_server": SERVER},
        }
        for layer, extra in expected.items():
            dev.initialize(self.run_dir, layer, PROJECT, BUCKET)
            actual = (self.live / layer / "upstream.auto.tfvars.json").read_text()
            self.assertEqual(json.loads(actual), {"project_id": PROJECT, **extra})
        target.assert_called_once_with(str(kubeconfig), PROJECT, ZONE, "kdp-dev")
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
        for rel in prepare_dev.ROOTS:
            layer = "bootstrap" if rel == "bootstrap/dev" else Path(rel).name
            backend = REPO / "infra" / rel / "backend.tf"
            self.assertRegex(backend.read_text(), rf'prefix\s*=\s*"dev/{layer}"')

    def private_environment(self):
        private = self.run_dir.parent
        config = private / "gcloud"
        config.mkdir()
        adc = config / "application_default_credentials.json"
        adc.write_text(json.dumps({"type": "authorized_user"}))
        return {
            "CLOUDSDK_CONFIG": str(config),
            "GOOGLE_APPLICATION_CREDENTIALS": str(adc),
            "KUBECONFIG": str(private / "kubeconfig"),
        }

    def test_refuse_environment_overrides(self):
        environment = self.private_environment()
        for key in (
            "STORAGE_EMULATOR_HOST", "GOOGLE_ENCRYPTION_KEY", "GOOGLE_KMS_ENCRYPTION_KEY",
            "CLOUDSDK_CORE_ACCOUNT", "CLOUDSDK_API_ENDPOINT_OVERRIDES_CONTAINER", "CLOUDSDK_CORE_LOG_HTTP",
            "SSLKEYLOGFILE", "TF_CLI_CONFIG_FILE", "TF_REATTACH_PROVIDERS", "KUBECONFIG",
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

    @patch("scripts.dev.check_backend")
    def test_platform_rejects_unreviewed_vars_before_state_access(self, check):
        (self.live / "platform/zzz.auto.tfvars.json").write_text("{}")
        with self.assertRaisesRegex(SystemExit, "Unexpected automatic variable file"):
            dev.check_layer(self.run_dir, "platform", PROJECT, BUCKET, "retire.tfplan")
        check.assert_not_called()

    @patch("scripts.dev.verify_identity", return_value="operator@example.invalid")
    @patch("scripts.dev.subprocess.check_output")
    def test_bootstrap_preflight_before_terraform(self, terraform, identity):
        env = self.private_environment()
        with patch.dict(os.environ, env, clear=True):
            self.assertEqual(dev.preflight(self.run_dir), identity.return_value)
            identity.assert_called_once_with()
            identity.reset_mock()
            with patch.dict(os.environ, {"GOOGLE_ENCRYPTION_KEY": "unexpected"}), self.assertRaises(SystemExit):
                dev.preflight(self.run_dir)
            stray = self.run_dir / "bootstrap/dev/extra.auto.tfvars"
            stray.touch()
            with self.assertRaises(SystemExit):
                dev.preflight(self.run_dir)
            stray.unlink()
            Path(env["GOOGLE_APPLICATION_CREDENTIALS"]).write_text('{"type":"service_account"}')
            with self.assertRaises(SystemExit):
                dev.preflight(self.run_dir)
            identity.assert_not_called()
        terraform.assert_not_called()

    @patch("scripts.dev.verify_identity")
    def test_stored_backend_overrides_rejected_before_state(self, identity):
        config = {"bucket": BUCKET, "prefix": "dev/bootstrap", "storage_custom_endpoint": "unexpected"}
        metadata = self.run_dir / "bootstrap/dev/.terraform/terraform.tfstate"
        metadata.parent.mkdir()
        metadata.write_text(json.dumps({"backend": {"type": "gcs", "config": config}}))
        with patch.dict(os.environ, self.private_environment(), clear=True), self.assertRaises(SystemExit):
            dev.preflight(self.run_dir)
        identity.assert_not_called()

    @patch("scripts.dev.subprocess.check_output")
    def test_placement_requires_only_validated_output_fields(self, command):
        command.return_value = json.dumps(GKE)
        self.assertEqual(dev.placement(self.run_dir), GKE)
        command.assert_called_once_with(["terraform", "output", "-json", "gke"],
                                        cwd=self.run_dir / "bootstrap/dev", text=True)
        for invalid in ({}, {**GKE, "billing_account_id": "unexpected"}, {**GKE, "node_count": True}):
            command.return_value = json.dumps(invalid)
            with self.assertRaises(SystemExit):
                dev.placement(self.run_dir)

    @patch("scripts.dev.check_backend")
    @patch("scripts.dev.output", return_value="node-identity")
    @patch("scripts.dev.placement", return_value=GKE)
    @patch("scripts.dev.subprocess.run")
    def test_changed_placement_stops_resume_and_teardown(self, run, placement, output, check):
        dev.initialize(self.run_dir, "cluster", PROJECT, BUCKET)
        run.reset_mock()
        path = self.live / "cluster/upstream.auto.tfvars.json"
        before = path.read_bytes()
        for change in ({"zone": "us-central1-a"}, {"node_count": 2}, {"machine_type": "e2-standard-2"}):
            placement.return_value = {**GKE, **change}
            for operation in (dev.initialize, dev.check_layer):
                with self.subTest(change=change), self.assertRaises(SystemExit):
                    operation(self.run_dir, "cluster", PROJECT, BUCKET)
        self.assertEqual(path.read_bytes(), before)
        run.assert_not_called()

    @patch("scripts.dev.check_backend")
    @patch("scripts.dev.placement", return_value=GKE)
    @patch("scripts.dev.output")
    @patch("scripts.dev.subprocess.run")
    def test_remapped_context_blocks_platform_init_and_preflight(self, run, output, placement, backend):
        output.side_effect = [ZONE, "kdp-dev"] * 2
        (self.run_dir.parent / "kubeconfig").touch()
        view = {
            "contexts": [{"name": f"gke_{PROJECT}_{ZONE}_kdp-dev", "context": {"cluster": "alias"}}],
            "clusters": [{"name": "alias", "cluster": {"server": "https://other.invalid"}}],
        }
        replies = [json.dumps(view), SERVER.removeprefix("https://")] * 2
        with patch("scripts.gke_target._read", side_effect=replies):
            for operation in (dev.initialize, dev.check_layer):
                with self.assertRaisesRegex(SystemExit, "differs"):
                    operation(self.run_dir, "platform", PROJECT, BUCKET)
        run.assert_not_called()

    @patch("scripts.dev.check_backend")
    @patch("scripts.dev.placement", return_value=GKE)
    @patch("scripts.dev.output")
    @patch("scripts.dev.verify_target", return_value=SERVER)
    @patch("scripts.dev.subprocess.check_output")
    def test_saved_plan_must_target_current_server(self, show, target, output, placement, backend):
        output.side_effect = [ZONE, "kdp-dev"] * 3
        path = self.live / "platform"
        plan = "platform.tfplan"
        (path / plan).touch()
        values = {"project_id": PROJECT, "zone": ZONE, "cluster_server": SERVER,
                  "kubeconfig_path": str(self.run_dir.parent / "kubeconfig")}
        (path / "upstream.auto.tfvars.json").write_text(json.dumps(values))
        variables = {key: {"value": value} for key, value in values.items()}
        show.return_value = json.dumps({"variables": variables})
        dev.check_layer(self.run_dir, "platform", PROJECT, BUCKET, plan)
        self.assertEqual(show.call_args.args[0], ["terraform", "show", "-json", plan])
        variables["cluster_server"]["value"] = "https://old.example.gke.goog"
        show.return_value = json.dumps({"variables": variables})
        with self.assertRaisesRegex(SystemExit, "saved plan"):
            dev.check_layer(self.run_dir, "platform", PROJECT, BUCKET, plan)
        target.return_value = "https://new.example.gke.goog"
        with self.assertRaisesRegex(SystemExit, "private inputs"):
            dev.check_layer(self.run_dir, "platform", PROJECT, BUCKET, plan)

    @patch("scripts.dev.check_backend")
    @patch("scripts.dev.inputs", return_value={"project_id": PROJECT, "node_service_account": "worker", **GKE})
    @patch("scripts.dev.subprocess.check_output")
    @patch("scripts.dev.check_platform_retired", side_effect=SystemExit("platform remains"))
    def test_saved_cluster_plan_checks_inputs_and_retirement(self, retired, show, inputs, backend):
        path = self.live / "cluster"
        (path / "upstream.auto.tfvars.json").write_text(json.dumps(inputs.return_value))
        variables = {key: {"value": value} for key, value in inputs.return_value.items()}
        for name, actions in (("cluster.tfplan", ["create"]), ("retire.tfplan", []),
                              ("cluster.tfplan", ["delete"]), ("cluster.tfplan", ["create", "delete"])):
            (path / name).touch()
            change = {"type": "google_container_cluster", "change": {"actions": actions}}
            show.return_value = json.dumps({"variables": variables, "resource_changes": [change]})
            with self.subTest(name=name, actions=actions):
                if actions == ["create"]:
                    dev.check_layer(self.run_dir, "cluster", PROJECT, BUCKET, name)
                    retired.assert_not_called()
                else:
                    with self.assertRaisesRegex(SystemExit, "platform remains"):
                        dev.check_layer(self.run_dir, "cluster", PROJECT, BUCKET, name)
                    retired.assert_called_once_with(self.run_dir, BUCKET)
                    retired.reset_mock()
        variables["zone"]["value"] = "us-central1-a"
        show.return_value = json.dumps({"variables": variables})
        with self.assertRaisesRegex(SystemExit, "saved plan"):
            dev.check_layer(self.run_dir, "cluster", PROJECT, BUCKET, "retire.tfplan")
        retired.assert_not_called()

    @patch("scripts.dev.check_backend")
    @patch("scripts.dev.subprocess.run")
    @patch("scripts.dev.subprocess.check_output")
    def test_cluster_retirement_verifies_platform_state(self, pull, describe, backend):
        path = self.live / "platform"
        (path / ".terraform").mkdir()
        pull.return_value = json.dumps({"lineage": "dev", "resources": [{"type": "kubernetes_namespace_v1"}]})
        with self.assertRaisesRegex(SystemExit, "empty platform state"):
            dev.check_platform_retired(self.run_dir, BUCKET)
        backend.assert_called_once_with(path, BUCKET, "dev/platform")
        self.assertEqual(pull.call_args.args[0], ["terraform", "state", "pull"])
        self.assertEqual(pull.call_args.kwargs["cwd"], path)
        pull.return_value = json.dumps({"lineage": "dev", "resources": []})
        dev.check_platform_retired(self.run_dir, BUCKET)
        describe.side_effect = subprocess.CalledProcessError(1, "gcloud")
        with self.assertRaisesRegex(SystemExit, "empty platform state"):
            dev.check_platform_retired(self.run_dir, BUCKET)

    @patch("scripts.dev.subprocess.check_output")
    def test_never_initialized_platform_requires_positive_listing(self, listing):
        prefix = f"gs://{BUCKET}/dev/"
        valid = f"{prefix}bootstrap/\n{prefix}cluster/\n{prefix}foundation/\n"
        listing.return_value = valid
        dev.check_platform_retired(self.run_dir, BUCKET)
        self.assertEqual(listing.call_args.args[0], ["gcloud", "storage", "ls", prefix])
        for result in ("", prefix + "bootstrap/", prefix + "cluster/", valid + prefix + "platform/",
                       valid + prefix + "platform/default.tfstate"):
            listing.return_value = result
            with self.subTest(listing=result), self.assertRaisesRegex(SystemExit, "unused platform"):
                dev.check_platform_retired(self.run_dir, BUCKET)
        listing.side_effect = subprocess.CalledProcessError(1, "gcloud")
        with self.assertRaisesRegex(SystemExit, "unused platform"):
            dev.check_platform_retired(self.run_dir, BUCKET)

    @patch("scripts.dev.check_backend")
    @patch("scripts.dev.inputs", return_value={"project_id": PROJECT})
    @patch("scripts.dev.subprocess.check_output")
    @patch("scripts.cluster_client.Client")
    @patch("scripts.retire.assert_retired", side_effect=SystemExit("workloads remain"))
    def test_namespace_deletion_requires_retired_workloads(self, retired, client, show, inputs, check):
        path = self.live / "platform"
        (path / "upstream.auto.tfvars.json").write_text(json.dumps(inputs.return_value))
        for name, actions in (("retire.tfplan", ["delete"]), ("platform.tfplan", ["delete", "create"])):
            (path / name).touch()
            show.return_value = json.dumps({
                "variables": {"project_id": {"value": PROJECT}},
                "resource_changes": [{"type": "kubernetes_namespace_v1", "change": {"actions": actions}}],
            })
            with self.subTest(name=name), self.assertRaisesRegex(SystemExit, "workloads remain"):
                dev.check_layer(self.run_dir, "platform", PROJECT, BUCKET, name)
            retired.assert_called_once_with(client.return_value)
            retired.reset_mock()

    @patch("scripts.dev.check_backend")
    @patch("scripts.dev.placement", return_value=GKE)
    @patch("scripts.dev.verify_target", return_value=SERVER)
    @patch("scripts.dev.output")
    @patch("scripts.dev.subprocess.run")
    def test_rebuild_requires_explicit_rebind(self, run, output, target, placement, check):
        output.side_effect = lambda path, key: {"location": ZONE, "cluster_name": "kdp-dev"}[key]
        dev.initialize(self.run_dir, "platform", PROJECT, BUCKET)
        platform = self.live / "platform"
        generated = platform / "upstream.auto.tfvars.json"
        old = json.loads(generated.read_text())
        run.reset_mock()
        target.return_value = "https://rebuilt.example.gke.goog"
        with self.assertRaisesRegex(SystemExit, "Upstream values changed"):
            dev.initialize(self.run_dir, "platform", PROJECT, BUCKET)
        run.assert_not_called()
        state = json.dumps({"lineage": "retired", "resources": []})
        with patch("scripts.dev.subprocess.check_output", return_value=state) as pull:
            dev.refresh_platform(self.run_dir, PROJECT, BUCKET)
        check.assert_any_call(platform, BUCKET, "dev/platform")
        self.assertEqual(run.call_args.args[0], [
            "gcloud", "storage", "objects", "describe", f"gs://{BUCKET}/dev/platform/default.tfstate",
        ])
        self.assertEqual(pull.call_args.args[0], ["terraform", "state", "pull"])
        self.assertEqual(pull.call_args.kwargs["cwd"], platform)
        self.assertEqual(json.loads(generated.read_text()), {**old, "cluster_server": target.return_value})
        if os.name == "posix":
            self.assertEqual(generated.stat().st_mode & 0o777, 0o600)
        dev.initialize(self.run_dir, "platform", PROJECT, BUCKET)
        dev.check_layer(self.run_dir, "platform", PROJECT, BUCKET)

    @patch("scripts.dev.subprocess.run")
    @patch("scripts.dev.subprocess.check_output")
    @patch("scripts.dev.check_backend")
    @patch("scripts.dev.inputs")
    def test_refresh_refuses_missing_unreadable_or_populated_state(self, inputs, check, pull, describe):
        path = self.live / "platform/upstream.auto.tfvars.json"
        before = {"project_id": PROJECT, "zone": ZONE, "cluster_server": SERVER,
                  "kubeconfig_path": str(self.run_dir.parent / "kubeconfig")}
        path.write_text(json.dumps(before))
        inputs.return_value = {**before, "cluster_server": "https://rebuilt.example.gke.goog"}
        for data in ("", "invalid", "{}", '{"resources":[]}', '{"lineage":"old","resources":[{}]}'):
            pull.return_value = data
            with self.subTest(data=data), self.assertRaisesRegex(SystemExit, "empty platform state"):
                dev.refresh_platform(self.run_dir, PROJECT, BUCKET)
        pull.side_effect = subprocess.CalledProcessError(1, ["terraform"])
        with self.assertRaisesRegex(SystemExit, "empty platform state"):
            dev.refresh_platform(self.run_dir, PROJECT, BUCKET)
        pull.reset_mock()
        describe.side_effect = subprocess.CalledProcessError(1, ["gcloud"])
        with self.assertRaisesRegex(SystemExit, "empty platform state"):
            dev.refresh_platform(self.run_dir, PROJECT, BUCKET)
        pull.assert_not_called()
        self.assertEqual(path.read_text(), json.dumps(before))

    @patch("scripts.dev.subprocess.run")
    @patch("scripts.dev.check_backend")
    @patch("scripts.dev.inputs")
    def test_refresh_refuses_target_changes_and_backend_mismatch(self, inputs, check, run):
        path = self.live / "platform/upstream.auto.tfvars.json"
        before = {"project_id": PROJECT, "zone": ZONE, "cluster_server": SERVER,
                  "kubeconfig_path": str(self.run_dir.parent / "kubeconfig")}
        path.write_text(json.dumps(before))
        for change in ({"project_id": "other-project"}, {"zone": "us-central1-a"},
                       {"kubeconfig_path": "/other"}, {"cluster_server": SERVER}):
            inputs.return_value = {**before, "cluster_server": "https://rebuilt.example.gke.goog", **change}
            with self.subTest(change=change), self.assertRaises(SystemExit):
                dev.refresh_platform(self.run_dir, PROJECT, BUCKET)
        check.side_effect = SystemExit("backend mismatch")
        with self.assertRaisesRegex(SystemExit, "backend mismatch"):
            dev.refresh_platform(self.run_dir, PROJECT, BUCKET)
        run.assert_not_called()
        self.assertEqual(path.read_text(), json.dumps(before))
