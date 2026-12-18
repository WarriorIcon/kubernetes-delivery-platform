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
    @patch("scripts.dev.check_legacy_state")
    @patch("scripts.dev.subprocess.run")
    def test_recovery_requires_complete_empty_gke_and_disk_inventories(self, run, legacy):
        clean = subprocess.CompletedProcess([], 0, "[]", "")
        run.return_value = clean
        dev.check_recovery_target(PROJECT, BUCKET)
        legacy.assert_called_once_with(BUCKET)
        self.assertEqual([c.args[0][1:3] for c in run.call_args_list], [["container", "clusters"], ["compute", "disks"]])
        for result in (subprocess.CompletedProcess([], 0, "[]", "partial list"),
                       subprocess.CompletedProcess([], 0, '[{"name":"remaining"}]', "")):
            for answers in ([result], [clean, result]):
                run.side_effect = answers
                with self.assertRaises(SystemExit):
                    dev.check_recovery_target(PROJECT, BUCKET)

    @patch("scripts.dev.check_backend")
    @patch("scripts.dev.inputs", return_value={"project_id": PROJECT, "node_service_account": "worker"})
    @patch("scripts.dev.subprocess.check_output")
    @patch("scripts.dev.check_recovery_target")
    @patch("scripts.dev.check_platform_retired")
    @patch("scripts.dev.cluster_settings")
    def test_saved_destroy_requires_known_addresses_and_prior_identities(self, settings, retired, recovery,
                                                                        show, inputs, backend):
        path = self.live / "cluster"
        (path / "retire.tfplan").touch()
        (path / "upstream.auto.tfvars.json").write_text(json.dumps(inputs.return_value))

        def deletion(address, name, resource_id, **attributes):
            before = dict(name=name, id=resource_id, project=PROJECT, **attributes)
            return {"address": address, "change": {"actions": ["delete"], "before": before}}

        def check(changes, network=False):
            values = {**inputs.return_value, **settings.return_value}
            show.return_value = json.dumps({"variables": {k: {"value": v} for k, v in values.items()},
                                           "resource_changes": changes})
            dev.check_layer(self.run_dir, "cluster", PROJECT, BUCKET, "retire.tfplan", network_only=network)

        region, zone = "us-east1", "us-east1-b"
        regional = f"projects/{PROJECT}/regions/{region}"
        network = [
            deletion("module.network.google_compute_network.cluster", "kdp-dev-vpc",
                     f"projects/{PROJECT}/global/networks/kdp-dev-vpc"),
            deletion("module.network.google_compute_subnetwork.cluster", "kdp-dev-nodes",
                     f"{regional}/subnetworks/kdp-dev-nodes", region=region),
            deletion("module.network.google_compute_router.cluster", "kdp-dev-router",
                     f"{regional}/routers/kdp-dev-router", region=region),
            deletion("module.network.google_compute_router_nat.outbound", "kdp-dev-nat",
                     f"{PROJECT}/{region}/kdp-dev-router/kdp-dev-nat", region=region, router="kdp-dev-router"),
        ]
        pool = deletion("module.gke.google_container_node_pool.workers[0]", "workers",
                        f"{PROJECT}/{zone}/kdp-dev/workers", location=zone, cluster="kdp-dev")
        for autopilot in (True, False):
            settings.return_value = (dict(mode="autopilot", region=region, zone="us-central1-a",
                                          machine_type="e2-standard-2", node_count=2)
                                     if autopilot else dict(GKE, zone=zone))
            location = region if autopilot else zone
            cluster = deletion("module.gke.google_container_cluster.this", "kdp-dev",
                               f"projects/{PROJECT}/locations/{location}/clusters/kdp-dev",
                               location=location, enable_autopilot=autopilot)
            full = [*network, cluster] if autopilot else [*network, cluster, pool]
            check(full)
            retired.assert_called_once_with(self.run_dir, PROJECT, BUCKET, location)
            retired.reset_mock()
            check(network[:2], network=True)
            recovery.assert_called_once_with(PROJECT, BUCKET)
            recovery.reset_mock()
            with self.assertRaises(SystemExit):
                check(full, network=True)
            with self.assertRaises(SystemExit):
                check(network)
            for partial in (True, False):
                selected = network if partial else full
                for item in selected:
                    before = item["change"]["before"]
                    for key in tuple(before):
                        with self.subTest(address=item["address"], field=key, partial=partial):
                            with patch.dict(before, {key: "other"}), self.assertRaises(SystemExit):
                                check(selected, network=partial)
                for extra in [pool, dict(network[0], address="google_compute_address.additional")]:
                    with self.assertRaises(SystemExit):
                        check([*selected, extra], network=partial)
            with patch.dict(cluster["change"], {"actions": ["delete", "create"]}), self.assertRaises(SystemExit):
                check(full)
            retired.assert_not_called()
            recovery.reset_mock()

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
        config = module / "vpc.tf"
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
        git("add", "--", "infra/modules/network/vpc.tf")
        config.write_bytes(b"# reviewed\n")
        with self.assertRaisesRegex(SystemExit, "staged"):
            dev.check_checkout(self.run_dir)
        git("restore", "--staged", "--", "infra/modules/network/vpc.tf")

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
        output.side_effect = [email]
        kubeconfig = self.private / "kubeconfig"
        kubeconfig.touch()
        expected = {
            "foundation": {},
            "cloud-run": {},
            "cluster": {"node_service_account": email},
        }
        for layer, extra in expected.items():
            dev.initialize(self.run_dir, layer, PROJECT, BUCKET)
            actual = (self.live / layer / "upstream.auto.tfvars.json").read_text()
            self.assertEqual(json.loads(actual), {"project_id": PROJECT, **extra})
        target.assert_not_called()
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

    def test_first_login_permits_absent_adc_only_in_the_dedicated_profile(self):
        env = self.private_environment()
        (self.private / "gcloud/application_default_credentials.json").unlink()
        with patch.dict(os.environ, env, clear=True):
            dev.check_environment(self.private, require_adc=False)
            with self.assertRaises(SystemExit):
                dev.check_environment(self.private)
            with patch.dict(os.environ, {"TF_VAR_project_id": "wrong"}), self.assertRaises(SystemExit):
                dev.check_environment(self.private, require_adc=False)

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
        replies = [json.dumps(view), SERVER.removeprefix("https://")]
        with patch("scripts.gke_target._read", side_effect=replies):

            with self.assertRaisesRegex(SystemExit, "differs"):
                dev.platform_target(self.run_dir, PROJECT, BUCKET)
        run.assert_not_called()

    @patch("scripts.dev.check_backend")
    @patch("scripts.dev.output", side_effect=[ZONE, "kdp-dev"])
    @patch("scripts.dev.verify_target", return_value=SERVER)
    def test_platform_uses_current_server_without_terraform_inputs(self, verify, output, backend):
        target = dev.platform_target(self.run_dir, PROJECT, BUCKET)
        verify.assert_called_once_with(str(self.private / "kubeconfig"), PROJECT, ZONE, "kdp-dev", self.live / "cluster")
        self.assertEqual(target["cluster_server"], SERVER)
        self.assertEqual(target["project_id"], PROJECT)
        self.assertFalse((self.live / "platform").exists())

    @patch("scripts.dev.subprocess.check_output")
    def test_legacy_state_must_be_absent_or_proven_empty(self, read):
        prefix = f"gs://{BUCKET}/dev/"
        live = prefix + "bootstrap/\n" + prefix + "cluster/\n"
        read.return_value = live
        dev.check_legacy_state(BUCKET)
        for state in ("{}", "garbage", '{"lineage":"old","resources":[{"type":"kubernetes_namespace_v1"}]}',
                      subprocess.CalledProcessError(1, "gcloud")):
            read.side_effect = [live + prefix + "platform/", state]
            with self.assertRaises(SystemExit):
                dev.check_legacy_state(BUCKET)
        read.side_effect = [live + prefix + "platform/", '{"lineage":"old","resources":[]}']
        dev.check_legacy_state(BUCKET)
        read.side_effect = ["", subprocess.CalledProcessError(1, "gcloud")]
        for _ in range(2):
            with self.assertRaises(SystemExit):
                dev.check_legacy_state(BUCKET)

    @patch("scripts.dev.check_legacy_state")
    @patch("scripts.dev.platform_target")
    @patch("scripts.cluster_client.Client")
    @patch("scripts.retire.assert_retired")
    def test_cluster_delete_requires_no_namespaces_workloads_or_pv(self, retired, client, target, legacy):
        target.return_value = {"location": ZONE}
        with self.assertRaisesRegex(SystemExit, "locations"):
            dev.check_platform_retired(self.run_dir, PROJECT, BUCKET, "us-east1")
        foreign = {"kind": "Deployment", "metadata": {"namespace": "orders", "name": "api"}}
        for inventory in (["namespace/app-dev"], ["", "pv/data"], ["", "", json.dumps({"items": [foreign]})]):
            client.return_value.side_effect = inventory
            with self.assertRaises(SystemExit):
                dev.check_platform_retired(self.run_dir, PROJECT, BUCKET, ZONE)
        client.return_value.side_effect = ["", "", '{"items":[]}']
        dev.check_platform_retired(self.run_dir, PROJECT, BUCKET, ZONE)
        retired.assert_called_with(client.return_value)
        self.assertIn("--all-namespaces", client.return_value.call_args.args)
        client.return_value.side_effect = ["", "", subprocess.CalledProcessError(1, "kubectl")]
        with self.assertRaises(subprocess.CalledProcessError):
            dev.check_platform_retired(self.run_dir, PROJECT, BUCKET, ZONE)

    def test_dedicated_cluster_checks_argocd_controllers_and_dependents(self):
        labels = {"app.kubernetes.io/name": "argocd-server", "app.kubernetes.io/instance": "argocd",
                  "app.kubernetes.io/managed-by": "Helm"}

        def resource(kind, name, namespace="argocd", parent=None):
            meta = {"namespace": namespace, "name": name, "uid": kind, "labels": labels}
            if parent:
                meta["ownerReferences"] = [{"uid": parent, "controller": True}]
            return {"metadata": meta, "kind": kind}

        expected = [resource("Service", "kubernetes", "default"), resource("Deployment", "dns", "kube-system"),
                    resource("Deployment", "argocd-server"), resource("Service", "argocd-server"),
                    resource("ReplicaSet", "argocd-server-123", parent="Deployment"),
                    resource("Pod", "argocd-server-123-456", parent="ReplicaSet")]

        def check(*extra):
            dev.check_dedicated_cluster(lambda *args: json.dumps({"items": [*expected, *extra]}))

        check()
        for extra in (resource("Deployment", "argocd-server", "other"), resource("Pod", "other", "default"),
                      resource("Deployment", "other"), resource("Pod", "unowned", parent="Other")):
            with self.subTest(item=extra), self.assertRaisesRegex(SystemExit, "unrelated workload"):
                check(extra)
        with patch.dict(labels, {"app.kubernetes.io/managed-by": "unknown"}), self.assertRaises(SystemExit):
            check()

    @patch("scripts.dev.check_backend")
    @patch("scripts.dev.subprocess.check_output")
    def test_foundation_plan_refuses_wrong_project_or_deletes(self, show, backend):
        path = self.live / "foundation"
        (path / "foundation.tfplan").touch()
        (path / "upstream.auto.tfvars.json").write_text(json.dumps({"project_id": PROJECT}))
        for project, action in ((PROJECT, "create"), ("other", "create"), (PROJECT, "delete")):
            show.return_value = json.dumps({"variables":{"project_id":{"value":project}},
                                           "resource_changes":[{"change":{"actions":[action]}}]})
            if project == PROJECT and action == "create":
                dev.check_layer(self.run_dir, "foundation", PROJECT, BUCKET, "foundation.tfplan")
            else:
                with self.assertRaises(SystemExit):
                    dev.check_layer(self.run_dir, "foundation", PROJECT, BUCKET, "foundation.tfplan")

    @patch("scripts.dev.check_backend")
    @patch("scripts.dev.cluster_settings", return_value=GKE)
    @patch("scripts.dev.inputs", return_value={"project_id": PROJECT, "node_service_account": "worker"})
    @patch("scripts.dev.subprocess.check_output")
    def test_cluster_plan_refuses_replacement_and_stale_inputs(self, show, inputs, settings, backend):
        path = self.live / "cluster"
        (path / "upstream.auto.tfvars.json").write_text(json.dumps(inputs.return_value))
        variables = {key: {"value": value} for key, value in {**inputs.return_value, **GKE}.items()}
        for name in ("cluster.tfplan", "retire.tfplan"):
            (path / name).touch()
        for actions in (["create"], ["delete"], ["create", "delete"]):
            change = {"type": "google_container_cluster", "change": {"actions": actions}}
            show.return_value = json.dumps({"variables": variables, "resource_changes": [change]})
            if actions == ["create"]:
                dev.check_layer(self.run_dir, "cluster", PROJECT, BUCKET, "cluster.tfplan")
            else:
                with self.assertRaisesRegex(SystemExit, "replacement"):
                    dev.check_layer(self.run_dir, "cluster", PROJECT, BUCKET, "cluster.tfplan")
        for key, other in (("mode", "autopilot"), ("region", "us-east1"), ("zone", "us-central1-a"), ("machine_type", "e2-medium"), ("node_count", 2),
                           ("project_id", "other-project"), ("node_service_account", "other-worker")):
            changed = {**variables, key: {"value": other}}
            show.return_value = json.dumps({"variables": changed})
            for name in ("cluster.tfplan", "retire.tfplan"):
                with self.subTest(key=key, name=name), self.assertRaisesRegex(SystemExit, "saved plan"):
                    dev.check_layer(self.run_dir, "cluster", PROJECT, BUCKET, name)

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
