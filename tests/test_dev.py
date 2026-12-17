"""Exercise Terraform initialization, private inputs and saved plan checks offline."""

import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from scripts import dev

REPO = Path(__file__).resolve().parents[1]
ROOTS = ("bootstrap/dev", *(f"live/dev/{layer}" for layer in dev.LAYERS))
PROJECT = "atlas-k8s-delivery-dev"
BUCKET = "tfstate-dev-" + "a" * 24
ZONE = "us-central1-b"
GKE = {"mode": "standard", "region": "us-central1", "zone": ZONE, "machine_type": "e2-standard-4", "node_count": 1}
SERVER = "https://dev.example.gke.goog"


class OperatorTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.run_dir = Path(tmp.name).resolve() / "repo/infra"
        self.private = Path(tmp.name).resolve() / "private"
        self.private.mkdir()
        runtime = patch.object(dev, "PRIVATE", self.private)
        runtime.start()
        self.addCleanup(runtime.stop)
        release = patch("scripts.release.load", return_value={"postgres": True})
        self.release = release.start()
        self.addCleanup(release.stop)
        self.live = self.run_dir / "live/dev"
        for rel in ROOTS:
            (self.run_dir / rel).mkdir(parents=True)

    @patch.dict(os.environ, {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}, clear=True)
    def test_checkout_uses_only_ignored_local_inputs(self):
        repo = self.run_dir.parent
        bootstrap = self.run_dir / "bootstrap/dev"
        module = self.run_dir / "modules/network"
        module.mkdir(parents=True)
        shutil.copy(REPO / ".gitignore", repo)
        for name in ("backend.tf.example", "terraform.tfvars.example"):
            shutil.copy(REPO / "infra/bootstrap/dev" / name, bootstrap)
        (bootstrap / "tests").mkdir()
        config = module / "main.tf"
        lock = bootstrap / ".terraform.lock.hcl"
        test = bootstrap / "tests/bootstrap.tftest.hcl"
        for file in (config, lock, test):
            file.write_bytes(b"# reviewed\n")

        def git(*args):
            subprocess.run([
                "git", "-c", "core.autocrlf=false", "-c", "core.hooksPath=.disabled-hooks",
                "-c", "user.name=Fixture", "-c", "user.email=fixture@example.invalid", *args,
            ], cwd=repo, check=True)

        git("init", "-q")
        git("add", "--", ".gitignore", "infra")
        git("commit", "--no-gpg-sign", "-qm", "Reviewed fixture")
        with self.assertRaisesRegex(SystemExit, "Copy terraform.tfvars.example"):
            dev.check_checkout(self.run_dir)
        (bootstrap / "terraform.tfvars").touch()
        dev.check_checkout(self.run_dir)

        for file in (config, lock, test, bootstrap / "backend.tf.example"):
            original = file.read_bytes()
            file.write_bytes(b"# local edits\n")
            with self.subTest(file=file), self.assertRaisesRegex(SystemExit, "Terraform edits"):
                dev.check_checkout(self.run_dir)
            file.write_bytes(original)
        test.unlink()
        with self.assertRaisesRegex(SystemExit, "missing"):
            dev.check_checkout(self.run_dir)
        git("restore", "--", "infra/bootstrap/dev/tests/bootstrap.tftest.hcl")
        config.write_bytes(b"# staged\n")
        git("add", "--", "infra/modules/network/main.tf")
        config.write_bytes(b"# reviewed\n")
        with self.assertRaisesRegex(SystemExit, "staged"):
            dev.check_checkout(self.run_dir)
        git("restore", "--staged", "--", "infra/modules/network/main.tf")

        backend = bootstrap / "backend.gcs.tf"
        backend.write_text("changed")
        with self.assertRaisesRegex(SystemExit, "backend.gcs.tf"):
            dev.check_checkout(self.run_dir)
        shutil.copy(bootstrap / "backend.tf.example", backend)
        dev.check_checkout(self.run_dir)

        if os.name == "posix":
            link = self.live / "cloud-run/promote.tfplan"
            link.symlink_to(bootstrap / "terraform.tfvars")
            with self.assertRaisesRegex(SystemExit, "linked"):
                dev.check_checkout(self.run_dir)
            link.unlink()

        for file in (bootstrap / "extra.tf", module / "override.tf", module / "extra.tf.json"):
            file.touch()
            with self.subTest(file=file), self.assertRaisesRegex(SystemExit, "unexpected Terraform"):
                dev.check_checkout(self.run_dir)
            file.unlink()

        # Simulate an accidentally tracked input with an empty fixture in this temporary repository.
        git("add", "-f", "infra/bootstrap/dev/terraform.tfvars")
        with self.assertRaisesRegex(SystemExit, "untracked and ignored"):
            dev.check_checkout(self.run_dir)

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

    def test_cloud_run_allows_only_the_documented_local_override(self):
        root = self.live / "cloud-run"
        (root / "terraform.tfvars").touch()
        dev.check_inputs(root)
        (root / "override.auto.tfvars.json").touch()
        with self.assertRaises(SystemExit):
            dev.check_inputs(root)

    @patch("scripts.dev.check_backend")
    @patch("scripts.dev.output")
    @patch("scripts.dev.subprocess.run")
    @patch("scripts.dev.verify_target", return_value=SERVER)
    def test_handoffs_exclude_billing(self, target, run, output, check):
        email = "kdp-dev-gke-nodes@" + PROJECT + ".iam.gserviceaccount.com"
        output.side_effect = [email, ZONE, "kdp-dev"]
        kubeconfig = self.private / "kubeconfig"
        kubeconfig.touch()
        expected = {
            "foundation": {},
            "cloud-run": {},
            "cluster": {"node_service_account": email},
            "platform": {"location": ZONE, "kubeconfig_path": str(kubeconfig), "cluster_server": SERVER,
                         "enable_database_namespace": True},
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
        for rel in ROOTS:
            layer = "bootstrap" if rel == "bootstrap/dev" else Path(rel).name
            backend = REPO / "infra" / rel / ("backend.tf.example" if layer == "bootstrap" else "backend.tf")
            self.assertRegex(backend.read_text(), rf'prefix\s*=\s*"dev/{layer}"')

    def private_environment(self):
        private = self.private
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
                    dev.check_environment(self.private)

    def test_accept_private_operator_environment(self):
        with patch.dict("os.environ", self.private_environment(), clear=True):
            dev.check_environment(self.private)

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
                        dev.check_environment(self.private)

    def test_refuse_missing_or_empty_adc(self):
        environment = self.private_environment()
        adc = Path(environment["GOOGLE_APPLICATION_CREDENTIALS"])
        with patch.dict("os.environ", environment, clear=True):
            adc.write_text("")
            with self.assertRaises(SystemExit):
                dev.check_environment(self.private)
            adc.unlink()
            with self.assertRaises(SystemExit):
                dev.check_environment(self.private)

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
    def test_cluster_settings_resolved_by_terraform(self, console):
        path = self.live / "cluster"
        console.return_value = json.dumps(json.dumps(GKE))
        self.assertEqual(dev.cluster_settings(path), GKE)
        self.assertEqual(console.call_args.args[0], ["terraform", "console", "-no-color"])
        self.assertEqual(console.call_args.kwargs["cwd"], path)
        console.return_value = json.dumps(json.dumps({**GKE, "project_id": "unexpected"}))
        with self.assertRaises(SystemExit):
            dev.cluster_settings(path)

    @patch("scripts.dev.check_backend")
    @patch("scripts.dev.output", return_value="node-identity")
    @patch("scripts.dev.subprocess.run")
    def test_cluster_overrides_and_legacy_handoff(self, run, output, check):
        cluster = self.live / "cluster"
        (cluster / "terraform.tfvars").write_text('zone = "us-central1-b"\n')
        dev.initialize(self.run_dir, "cluster", PROJECT, BUCKET)
        run.reset_mock()
        generated = cluster / "upstream.auto.tfvars.json"
        expected = {"project_id": PROJECT, "node_service_account": "node-identity"}
        self.assertEqual(json.loads(generated.read_text()), expected)
        legacy = json.dumps({**expected, **GKE})
        generated.write_text(legacy)
        for operation in (dev.initialize, dev.check_layer):
            with self.assertRaises(SystemExit):
                operation(self.run_dir, "cluster", PROJECT, BUCKET)
        self.assertEqual(generated.read_text(), legacy)
        run.assert_not_called()

    @patch("scripts.dev.check_backend")
    @patch("scripts.dev.output")
    @patch("scripts.dev.subprocess.run")
    def test_remapped_context_blocks_platform_init_and_preflight(self, run, output, backend):
        output.side_effect = [ZONE, "kdp-dev"] * 2
        (self.private / "kubeconfig").touch()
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
    @patch("scripts.dev.output")
    @patch("scripts.dev.verify_target", return_value=SERVER)
    @patch("scripts.dev.subprocess.check_output")
    def test_saved_plan_must_target_current_server(self, show, target, output, backend):
        output.side_effect = [ZONE, "kdp-dev"] * 3
        path = self.live / "platform"
        plan = "platform.tfplan"
        (path / plan).touch()
        values = {"project_id": PROJECT, "location": ZONE, "cluster_server": SERVER,
                  "enable_database_namespace": True,
                  "kubeconfig_path": str(self.private / "kubeconfig")}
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
    @patch("scripts.dev.cluster_settings", return_value=GKE)
    @patch("scripts.dev.inputs", return_value={"project_id": PROJECT, "node_service_account": "worker"})
    @patch("scripts.dev.subprocess.check_output")
    @patch("scripts.dev.check_platform_retired", side_effect=SystemExit("platform remains"))
    def test_saved_cluster_plan_checks_inputs_and_retirement(self, retired, show, inputs, settings, backend):
        path = self.live / "cluster"
        (path / "upstream.auto.tfvars.json").write_text(json.dumps(inputs.return_value))
        variables = {key: {"value": value} for key, value in {**inputs.return_value, **GKE}.items()}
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
        for key, other in (("mode", "autopilot"), ("region", "us-east1"), ("zone", "us-central1-a"), ("machine_type", "e2-medium"), ("node_count", 2),
                           ("project_id", "other-project"), ("node_service_account", "other-worker")):
            changed = {**variables, key: {"value": other}}
            show.return_value = json.dumps({"variables": changed})
            for name in ("cluster.tfplan", "retire.tfplan"):
                with self.subTest(key=key, name=name), self.assertRaisesRegex(SystemExit, "saved plan"):
                    dev.check_layer(self.run_dir, "cluster", PROJECT, BUCKET, name)
        retired.assert_not_called()

    @patch("scripts.dev.check_backend")
    @patch("scripts.dev.subprocess.run")
    @patch("scripts.dev.subprocess.check_output")
    def test_cluster_retirement_verifies_platform_state(self, pull, describe, backend):
        path = self.live / "platform"
        (path / ".terraform").mkdir()
        (path / ".terraform/terraform.tfstate").touch()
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
        # An offline init may have populated a provider cache without configuring a backend.
        (self.live / "platform/.terraform").mkdir()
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
                "resource_changes": [{
                    "type": "kubernetes_namespace_v1",
                    "address": 'module.baseline["app-dev"].kubernetes_namespace_v1.workload',
                    "change": {"actions": actions, "before": {"id": "app-dev", "metadata": [{"name": "app-dev"}]}},
                }],
            })
            with self.subTest(name=name), self.assertRaisesRegex(SystemExit, "workloads remain"):
                dev.check_layer(self.run_dir, "platform", PROJECT, BUCKET, name)
            retired.assert_called_once_with(client.return_value)
            retired.reset_mock()
            for name_before in ("lab-dev", "other-client", "data-dev", None):
                saved = json.loads(show.return_value)
                change = saved["resource_changes"][0]["change"]
                change["before"] = {"id": name_before, "metadata": [{"name": name_before}]} if name_before else None
                show.return_value = json.dumps(saved)
                with self.subTest(namespace=name_before), self.assertRaisesRegex(SystemExit, "namespace"):
                    dev.check_layer(self.run_dir, "platform", PROJECT, BUCKET, name)
                retired.assert_not_called()

    def test_database_namespace_requires_matching_address_id_and_release(self):
        before = {"id": "data-dev", "metadata": [{"name": "data-dev"}]}
        item = {"address": 'module.baseline["data-dev"].kubernetes_namespace_v1.workload',
                "type": "kubernetes_namespace_v1", "change": {"actions": ["delete"], "before": before}}
        dev.check_namespace_deletions([item], True)
        with self.assertRaises(SystemExit):
            dev.check_namespace_deletions([item], False)
        with self.assertRaises(SystemExit):
            dev.check_namespace_deletions([dict(item, address="other")], True)
        before["id"] = "different"
        with self.assertRaises(SystemExit):
            dev.check_namespace_deletions([item], True)

    @patch("scripts.dev.check_backend")
    @patch("scripts.dev.verify_target", return_value=SERVER)
    @patch("scripts.dev.output")
    @patch("scripts.dev.subprocess.run")
    def test_rebuild_requires_explicit_rebind(self, run, output, target, check):
        output.side_effect = lambda path, key: {"location": ZONE, "cluster_name": "kdp-dev"}[key]
        dev.initialize(self.run_dir, "platform", PROJECT, BUCKET)
        platform = self.live / "platform"
        generated = platform / "upstream.auto.tfvars.json"
        old = json.loads(generated.read_text())
        run.reset_mock()
        self.release.return_value = {"postgres": False}
        with self.assertRaisesRegex(SystemExit, "private inputs"):
            dev.check_layer(self.run_dir, "platform", PROJECT, BUCKET)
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
        self.assertEqual(json.loads(generated.read_text()), {**old, "cluster_server": target.return_value,
                                                                 "enable_database_namespace": False})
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
        before = {"project_id": PROJECT, "location": ZONE, "cluster_server": SERVER,
                  "kubeconfig_path": str(self.private / "kubeconfig")}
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
    def test_refresh_needs_old_location_and_empty_state_for_migration(self, inputs, check, run):
        path = self.live / "platform/upstream.auto.tfvars.json"
        current = {"project_id": PROJECT, "location": "us-central1", "cluster_server": SERVER,
                   "kubeconfig_path": str(self.private / "kubeconfig")}
        inputs.return_value = current
        for key in ("zone", "location"):
            before = {**current, "cluster_server": "https://old.example.gke.goog"}
            del before["location"]
            before[key] = ZONE
            path.write_text(json.dumps(before))
            for confirmation in (None, "us-central1-a"):
                with self.assertRaises(SystemExit):
                    dev.refresh_platform(self.run_dir, PROJECT, BUCKET, confirmation)
            with patch("scripts.dev.require_empty_platform", side_effect=SystemExit("busy")), self.assertRaises(SystemExit):
                dev.refresh_platform(self.run_dir, PROJECT, BUCKET, ZONE)
            self.assertEqual(json.loads(path.read_text()), before)
            with patch("scripts.dev.require_empty_platform") as empty:
                dev.refresh_platform(self.run_dir, PROJECT, BUCKET, ZONE)
                empty.assert_called_once_with(path.parent, BUCKET)
            self.assertEqual(json.loads(path.read_text()), current)

    @patch("scripts.dev.subprocess.run")
    @patch("scripts.dev.check_backend")
    @patch("scripts.dev.inputs")
    def test_refresh_refuses_target_changes_and_backend_mismatch(self, inputs, check, run):
        path = self.live / "platform/upstream.auto.tfvars.json"
        before = {"project_id": PROJECT, "location": ZONE, "cluster_server": SERVER,
                  "kubeconfig_path": str(self.private / "kubeconfig")}
        path.write_text(json.dumps(before))
        for change in ({"project_id": "other-project"}, {"location": "us-central1-a"},
                       {"kubeconfig_path": "/other"}, {"cluster_server": SERVER}):
            inputs.return_value = {**before, "cluster_server": "https://rebuilt.example.gke.goog", **change}
            with self.subTest(change=change), self.assertRaises(SystemExit):
                dev.refresh_platform(self.run_dir, PROJECT, BUCKET)
        check.side_effect = SystemExit("backend mismatch")
        with self.assertRaisesRegex(SystemExit, "backend mismatch"):
            dev.refresh_platform(self.run_dir, PROJECT, BUCKET)
        run.assert_not_called()
        self.assertEqual(path.read_text(), json.dumps(before))

    @patch("scripts.dev.check_backend")
    @patch("scripts.dev.subprocess.check_output")
    def test_cloud_run_saved_plan_requires_target_phase_and_recorded_revisions(self, show, backend):
        path = self.live / "cloud-run"
        (path / "upstream.auto.tfvars.json").write_text(json.dumps({"project_id": PROJECT}))
        settings = {"service_name": "orders", "account_id": "orders-dev", "region": "us-east1",
                    "stable_image": "image-a", "candidate_image": "image-b"}
        service = {"project": PROJECT, "location": "us-east1", "name": "orders"}
        for phase in dev.RUN_PHASES:
            revisions = ["orders-a", "orders-b"][:{"stable": 0, "stage": 1}.get(phase, 2)]
            values = {**settings, "project_id": PROJECT, "phase": phase,
                      "stable_revision": revisions[0] if revisions else "",
                      "candidate_revision": revisions[1] if len(revisions) == 2 else ""}
            image = "image-a" if phase == "stable" else "image-b"
            traffic = [{"type": "TRAFFIC_TARGET_ALLOCATION_TYPE_LATEST", "percent": 100}]
            if revisions:
                percent = {"canary": 10, "half": 50, "promote": 100}.get(phase, 0)
                traffic = [{"type": "TRAFFIC_TARGET_ALLOCATION_TYPE_REVISION", "percent": p, "revision": rev}
                           for rev, p in zip(revisions, [100 - percent, percent]) if p]
            after = {**service, "template": [{"containers": [{"image": image}]}], "traffic": traffic}
            for retire in (False, True):
                plan = "retire.tfplan" if retire else phase + ".tfplan"
                (path / plan).touch()
                action = "delete" if retire else "create" if phase == "stable" else "update"
                saved = {"variables": {key: {"value": value} for key, value in values.items()},
                         "resource_changes": [{"address": "module.service.google_cloud_run_v2_service.this",
                                               "change": {"actions": [action], "after": after, "before": service}}]}
                show.side_effect = [json.dumps(saved), json.dumps(json.dumps(settings))]
                dev.check_layer(self.run_dir, "cloud-run", PROJECT, BUCKET, plan, revisions, phase if retire else None)
                self.assertIn("-var=phase=stable", show.call_args.args[0])

    def test_canary_rejects_full_cutover_wrong_revision_and_tagged_routes(self):
        route = {"type": "TRAFFIC_TARGET_ALLOCATION_TYPE_REVISION", "percent": 90, "revision": "orders-a"}
        candidate = {**route, "percent": 10, "revision": "orders-b"}
        for traffic in ([], [{**candidate, "percent": 100}], [route, {**candidate, "revision": "orders-c"}],
                        [route, {**candidate, "tag": "direct"}], [route, candidate, candidate]):
            with self.assertRaisesRegex(SystemExit, "traffic"):
                dev.check_traffic(traffic, "canary", "orders-a", "orders-b")

    @patch("scripts.dev._settings")
    def test_cloud_run_rejects_stale_or_destructive_plans(self, console):
        settings = {"service_name": "orders", "account_id": "orders-dev", "region": "us-east1",
                    "stable_image": "image-a", "candidate_image": "image-b"}
        console.side_effect = lambda *args: settings.copy()
        expected = {**settings, "phase": "stage", "stable_revision": "orders-a", "candidate_revision": ""}
        service = {"project": PROJECT, "location": "us-east1", "name": "orders",
                   "template": [{"containers": [{"image": "image-b"}]}]}
        change = {"actions": ["update"], "after": service}
        item = {"address": "module.service.google_cloud_run_v2_service.this", "change": change}
        for overrides, changes in [
            ({"phase": "promote"}, [item]), ({"stable_revision": "wrong"}, [item]),
            ({"account_id": "another"}, [item]), ({"candidate_image": "stale"}, [item]),
            ({}, []), ({}, [{**item, "change": {"actions": ["delete"]}}]),
            ({}, [{**item, "change": {"actions": ["create", "delete"]}}]),
            ({}, [{**item, "change": {**change, "after": {**service, "project": "other"}}}]),
        ]:
            saved = {"variables": {k: {"value": v} for k, v in {**expected, **overrides}.items()},
                     "resource_changes": changes}
            with self.assertRaises(SystemExit):
                dev.check_run_plan(self.live / "cloud-run", saved, PROJECT, "stage.tfplan", ["orders-a"], None)


class CloudRunProbeTests(unittest.TestCase):
    def test_documented_probe_requires_one_expected_version_per_successful_response(self):
        doc = (REPO / "docs/cloud-run.md").read_text()
        probe = next(block for block in doc.split("```") if block.startswith("bash\nprobe_versions()"))
        script = probe.removeprefix("bash\n") + """
response=$2
curl() {
    case "$response" in
        curl-error) return 22 ;;
        split) echo "Version: $((i % 2 + 1)).0.0"; echo 200 ;;
        *) printf '%s' "$response" ;;
    esac
}
probe_versions "$1"
"""
        stable, candidate = "Version: 1.0.0\n200", "Version: 2.0.0\n200"
        for phase, reply, ok in [
            ("canary", "split", True), ("half", "split", True), ("rollback", "split", False),
            ("rollback", stable, True), ("promote", candidate, True), ("promote", stable, False),
            ("stable", candidate, False), ("canary", stable, False), ("stage", "Version: 1.0.0\n302", False),
            ("rollback", "{}\n200", False), ("rollback", "Version: 3.0.0\n200", False),
            ("rollback", "Version: 1.0.0\n" + stable, False), ("rollback", "curl-error", False),
        ]:
            with self.subTest(phase=phase, reply=reply):
                result = subprocess.run(["bash", "-c", script, "probe", phase, reply], capture_output=True)
                self.assertEqual(result.returncode == 0, ok)
