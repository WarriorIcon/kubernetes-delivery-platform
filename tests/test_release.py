"""Test release locks and anonymous registry access without network or credentials."""

from contextlib import redirect_stderr, redirect_stdout
from copy import deepcopy
from hashlib import sha256
import io
import json
import os
from pathlib import Path
import shutil
import tempfile
import unittest
from unittest.mock import Mock, call, patch

import yaml

from scripts import release


REPO = "https://github.com/example-owner/demo-platform.git"
REVISION = "1" * 40
PACKAGE = "example-owner/orders"
APP = "applications/orders/dev"
OVERLAY = "kubernetes-baseline/network-policies/overlays/orders"
EXAMPLE = "examples/release-a-b/orders/release-b.yaml"
VALUES = f"../../../{APP}/values.yaml"
IMAGE = f"../../../{APP}/image.yaml"
CANDIDATE = f"../../../{EXAMPLE}"
DESCRIPTOR = {"digest": "sha256:" + "a" * 64}
MANIFEST = {"schemaVersion": 2, "mediaType": release.MANIFESTS[0], "config": DESCRIPTOR, "layers": [DESCRIPTOR]}
TOKEN = b'{"token":"anonymous-marker"}'


def reference(body):
    return f"ghcr.io/{PACKAGE}@sha256:" + sha256(body).hexdigest()


class ReleaseTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        home = Path(temp.name).resolve()
        private = patch.object(Path, "home", return_value=home)
        private.start()
        self.addCleanup(private.stop)
        self.root = home / "checkout/infra"
        self.root.mkdir(parents=True)
        self.runtime = release.private_dir(self.root.parent)
        self.lock = self.runtime / "release.json"
        git = patch("scripts.release.subprocess.check_output", return_value=REVISION + "\n")
        self.head = git.start()
        self.addCleanup(git.stop)
        network = patch("scripts.release.http.client.HTTPSConnection")
        self.network = network.start()
        self.addCleanup(network.stop)
        self.response = self.network.return_value.getresponse.return_value
        self.response.status = 200
        self.fixture()

    def fixture(self, *, body=None, image=None, candidate=None, postgres=False):
        """Build a synthetic orders checkout with only the reviewed release inputs."""
        self.body = body or json.dumps(MANIFEST).encode()
        self.image = image or reference(self.body)
        self.expected = {
            "repo": REPO, "revision": REVISION, "workload": "orders", "postgres": postgres,
            "image": self.image, "candidate": candidate.get("image", self.image) if candidate is not None else None,
        }
        self.names = release.sources(self.root, self.expected)
        self.sources = []
        values = {f"{APP}/values.yaml": {}, f"{APP}/image.yaml": {"image": self.image}, EXAMPLE: candidate}
        for name in self.names:
            path = self.root.parent / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(yaml.safe_dump(values[name]) if name in values else name)
            self.sources.append(path.read_bytes())
        self.response.read.side_effect = [*self.sources, TOKEN, self.body]

    def prepare(self):
        return release.prepare(self.root, REPO, "orders")

    def synced_tree(self, phase):
        root = release.root_source(self.expected, phase)
        sources = {"kdp-root": root}
        for child in release.children(root):
            sources[child["metadata"]["name"]] = child["spec"]["source"]
        return {
            name: {
                "metadata": {"name": name},
                "spec": {"source": deepcopy(source)},
                "status": {
                    "health": {"status": "Healthy"},
                    "sync": {"status": "Synced", "revision": REVISION,
                             "comparedTo": {"source": deepcopy(source)}},
                },
            } for name, source in sources.items()
        }

    def test_synced_tree_requires_complete_selected_release(self):
        self.fixture(candidate={})
        for phase in ("network", "a", "b"):
            apps = self.synced_tree(phase)
            self.assertEqual(release.verify_sync(self.expected, "current", apps.values()), phase)
            if phase != "network":
                self.assertEqual(release.verify_sync(self.expected, phase, apps.values()), phase)
            with self.assertRaises(SystemExit):
                release.verify_sync(self.expected, "b" if phase == "a" else "a", apps.values())
            del apps["network-policy"]
            with self.assertRaises(SystemExit):
                release.verify_sync(self.expected, "current", apps.values())

    def test_same_commit_cannot_mask_wrong_desired_or_compared_sources(self):
        self.fixture(candidate={})
        for name, change in (
            ("kdp-root", release.root_source(self.expected, "a")),
            ("network-policy", {"path": "other"}),
            ("orders", {"helm": {"valueFiles": [CANDIDATE]}}),
            ("orders", {"helm": {"valueFiles": [VALUES, CANDIDATE]}}),
            ("orders", {"helm": {"valueFiles": [VALUES, CANDIDATE, IMAGE]}}),
            ("orders", {"helm": {"valueFiles": ["other", VALUES, IMAGE, CANDIDATE]}}),
        ):
            for desired in (True, False):
                with self.subTest(name=name, change=change, desired=desired):
                    apps = self.synced_tree("b")
                    app = apps[name]
                    state = app["spec"] if desired else app["status"]["sync"]["comparedTo"]
                    state["source"].update(change)
                    with self.assertRaises(SystemExit):
                        release.verify_sync(self.expected, "b", apps.values())

    def test_separate_checkouts_never_reuse_a_release_lock(self):
        self.prepare()
        other = self.root.parent.parent / "other/infra"
        other.mkdir(parents=True)
        self.assertNotEqual(self.runtime, release.private_dir(other.parent))
        with self.assertRaisesRegex(SystemExit, "release.json"):
            release.load(other)

    def test_anonymous_verification_and_offline_load(self):
        (self.root.parent / APP / "unrelated.yaml").touch()
        self.assertEqual(self.prepare(), self.expected)
        self.assertEqual(self.head.call_args.args[0], ["git", "rev-parse", "--verify", "HEAD^{commit}"])
        self.assertEqual(self.head.call_args.kwargs["cwd"], self.root.parent)
        self.assertFalse(list(self.root.parent.rglob("release.json")))
        if os.name == "posix":
            self.assertEqual(self.lock.stat().st_mode & 0o777, 0o600)
            self.assertEqual(self.runtime.stat().st_mode & 0o777, 0o700)
        self.assertEqual(json.loads(self.lock.read_bytes()), self.expected)
        calls = self.network.return_value.request.call_args_list
        self.assertEqual(len(calls), len(self.sources) + 2)
        for request, name in zip(calls[:-2], self.names, strict=True):
            self.assertEqual(request.args, ("GET", f"/example-owner/demo-platform/{REVISION}/{name}"))
        self.assertIn("scope=repository%3Aexample-owner%2Forders%3Apull", calls[-2].args[1])
        self.assertTrue(all("Authorization" not in call.kwargs["headers"] for call in calls[:-1]))
        self.assertEqual(calls[-1].args[1], f"/v2/{PACKAGE}/manifests/{self.image.split('@')[1]}")
        self.assertEqual(calls[-1].kwargs["headers"]["Authorization"], "Bearer anonymous-marker")
        self.assertEqual([c.args[0] for c in self.network.call_args_list],
                         ["raw.githubusercontent.com"] * len(self.sources) + ["ghcr.io", "ghcr.io"])
        self.network.reset_mock()
        self.assertEqual(release.load(self.root), self.expected)
        self.network.assert_not_called()

    def test_recovery_needs_no_historical_image_or_deployment_authority(self):
        with patch.object(release, "_verify_image", side_effect=AssertionError("registry unavailable")):
            release.save(self.root, self.expected, recovery=True)
            self.assertEqual(release.load(self.root, recovery=True), self.expected)
            self.assertFalse(self.lock.exists())
            with self.assertRaises(SystemExit):
                release.load(self.root)
            self.network.assert_not_called()
            self.fixture(image=reference(b"other"))
            with self.assertRaises(SystemExit):
                release.save(self.root, self.expected, recovery=True)

    def test_bare_recovery_allows_corrected_selection_without_rebinding_an_existing_release(self):
        http = self.root.parent / "applications/hello-world/dev"
        http.mkdir(parents=True)
        (http / "values.yaml").write_text("{}")
        (http / "image.yaml").write_text(yaml.safe_dump({"image": self.image}))
        wrong = release._binding(self.root, REPO, "hello-world")
        release.remember_bare_cluster(self.root, wrong)
        self.assertEqual(release.load(self.root, recovery=True), wrong)
        self.fixture(postgres=True)
        release.remember_bare_cluster(self.root, self.expected)
        self.assertEqual(release.load(self.root, recovery=True), self.expected)
        self.assertFalse(self.lock.exists())
        self.assertFalse((self.runtime / "recovery.json").exists())
        self.network.assert_not_called()
        release.remember_bare_cluster(self.root, wrong)
        self.assertEqual(self.prepare(), self.expected)
        with self.assertRaises(SystemExit):
            release.remember_bare_cluster(self.root, wrong)
        with self.assertRaises(SystemExit):
            release.prepare(self.root, REPO, "hello-world")

    def test_existing_release_cannot_be_rebound(self):
        self.prepare()
        before = self.lock.stat()
        self.response.read.side_effect = [*self.sources, TOKEN, self.body]
        self.prepare()
        self.assertEqual(self.lock.stat().st_mtime_ns, before.st_mtime_ns)
        self.network.reset_mock()
        with self.assertRaises(SystemExit):
            release.prepare(self.root, "https://github.com/example-owner/other.git", "orders")
        self.assertEqual(release.load(self.root), self.expected)
        self.fixture(image=reference(b"other"))
        with self.assertRaises(SystemExit):
            self.prepare()
        self.fixture()
        self.head.return_value = "2" * 40
        with self.assertRaises(SystemExit):
            self.prepare()
        self.network.assert_not_called()
        self.assertEqual(json.loads(self.lock.read_bytes()), self.expected)

    def test_changed_checkout_during_verification_leaves_no_lock(self):
        self.head.side_effect = [REVISION, "2" * 40]
        with self.assertRaisesRegex(SystemExit, "HEAD changed"):
            self.prepare()
        self.assertFalse(self.lock.exists())

    @unittest.skipUnless(os.name == "posix", "Linux filesystem permissions and links")
    def test_refuses_linked_or_shared_runtime_before_contacting_github(self):
        self.runtime.parent.mkdir(parents=True)
        self.runtime.symlink_to(self.root)
        with self.assertRaises(SystemExit):
            self.prepare()
        self.runtime.unlink()
        self.runtime.mkdir()
        self.runtime.chmod(0o755)
        with self.assertRaises(SystemExit):
            self.prepare()
        self.network.assert_not_called()
        self.assertFalse(self.lock.exists())

    def argo_fixture(self):
        source = self.root.parent / "argocd"
        shutil.copytree(Path(__file__).resolve().parents[1] / "argocd", source, dirs_exist_ok=True)
        pins = yaml.safe_load((source / "bootstrap/upstream.yaml").read_text())
        names = ["crds/application-crd.yaml", "crds/applicationset-crd.yaml",
                 "crds/appproject-crd.yaml"]
        self.assertCountEqual(pins["sha256"], names)
        pins["sha256"] = {name: sha256(name.encode()).hexdigest() for name in names}
        (source / "bootstrap/upstream.yaml").write_text(yaml.safe_dump(pins))
        self.response.read.side_effect = [name.encode() for name in sorted(names)]
        return self.runtime / "argo-install"

    def test_unverified_argo_download_does_not_stage_an_install(self):
        cache = self.argo_fixture()
        self.response.read.side_effect = [b"mismatch"]
        with self.assertRaisesRegex(SystemExit, "checksum"):
            release.stage_argo(self.root, self.expected)
        self.assertFalse(cache.exists())

    def test_one_pinned_image_needs_no_candidate_or_ghcr(self):
        self.fixture(image="registry.example.org:5000/tenant/orders@" + DESCRIPTOR["digest"])
        root = Path(__file__).resolve().parents[1]
        self.assertIn(release.ROOT_TEMPLATE, self.names)
        for chart in (release.CHART, release.ROOT_CHART):
            self.assertCountEqual(
                [p.relative_to(root).as_posix() for p in (root / chart).rglob("*") if p.is_file()],
                [name for name in self.names if name.startswith(chart + "/")],
            )
        self.assertIn(f"{OVERLAY}/kustomization.yaml", self.names)
        self.assertIn("kubernetes-baseline/network-policies/base/kustomization.yaml", self.names)
        self.assertNotIn(EXAMPLE, self.names)
        self.assertNotIn(f"{APP}/migrate.yaml", self.names)
        self.assertNotIn(f"{OVERLAY}/postgres.yaml", self.names)
        lock = self.prepare()
        self.assertEqual(lock, self.expected)
        self.assertEqual(release.load(self.root), lock)
        self.assertEqual({c.args[0] for c in self.network.call_args_list}, {"raw.githubusercontent.com"})
        cache = self.argo_fixture()
        with redirect_stdout(io.StringIO()):
            release.stage_argo(self.root, lock)
        release.stage_argo(self.root, lock, check=True)
        app = yaml.safe_load((cache / "child-orders.yaml").read_text())
        self.check_network(cache, ["app-dev"])
        self.assertEqual(app["metadata"]["name"], "orders")
        self.assertEqual(app["spec"]["source"], {
            "repoURL": REPO, "targetRevision": REVISION, "path": "helm/charts/http-application",
            "helm": {"valueFiles": [VALUES, IMAGE]},
        })
        for path in ("promote.yaml", "rollback.yaml"):
            self.assertFalse((cache / path).exists())

    @patch("scripts.release._verify_image")
    def test_distinct_ghcr_images_are_each_verified(self, verify):
        other = "ghcr.io/demo/preview@" + DESCRIPTOR["digest"]
        self.fixture(candidate={"image": other})
        self.assertEqual(self.prepare(), self.expected)
        self.assertEqual(verify.call_count, 2)
        verify.assert_has_calls([call(PACKAGE, self.image.split("@")[1]),
                                 call("demo/preview", DESCRIPTOR["digest"])], any_order=True)

    def test_migration_and_database_policy_must_be_enabled_together(self):
        self.fixture(postgres=True)
        for name in (f"{APP}/migrate.yaml", f"{OVERLAY}/postgres.yaml"):
            path = self.root.parent / name
            path.unlink()
            with self.subTest(missing=name), self.assertRaises(SystemExit):
                self.prepare()
            path.write_text(name)
        self.network.assert_not_called()

    def test_unknown_workload_rejected_before_network(self):
        for name in ("../other", "invalid_name", "network-policy", "http-client", "kubernetes",
                     "probe", "a" * 54, "0app", "orders-", "not-present"):
            with self.subTest(name=name), self.assertRaises(SystemExit):
                release.prepare(self.root, REPO, name)
        self.network.assert_not_called()

    def test_stage_and_recheck_without_overwriting(self):
        self.fixture(candidate={"env": {"MODE": "preview"}})
        cache = self.argo_fixture()
        with redirect_stdout(io.StringIO()):
            release.stage_argo(self.root, self.expected)
            release.stage_argo(self.root, self.expected)  # Reuse the three verified CRDs.
        checks = (cache / "SHA256SUMS").read_text().splitlines()
        self.assertEqual({line.split()[1] for line in checks}, {
            "application-crd.yaml", "applicationset-crd.yaml", "appproject-crd.yaml",
            "delivery.yaml", "platform-network.yaml", "platform-root.yaml", "cluster.yaml",
            "root.yaml", "app-dev-network.yaml", "child-network-policy.yaml", "child-orders.yaml",
            "deploy.yaml", "promote.yaml", "rollback.yaml",
        })
        for check in checks:
            digest, name = check.split()
            self.assertEqual(sha256((cache / name).read_bytes()).hexdigest(), digest)
        path = cache / "child-orders.yaml"
        path.write_text("manual change")
        with self.assertRaisesRegex(SystemExit, "Unexpected changes"):
            release.stage_argo(self.root, self.expected)
        self.assertEqual(path.read_text(), "manual change")

    def test_check_rejects_changed_or_missing_manifests_without_fetching(self):
        self.fixture(candidate={"env": {"MODE": "preview"}})
        cache = self.argo_fixture()
        with redirect_stdout(io.StringIO()):
            release.stage_argo(self.root, self.expected)
        self.network.reset_mock()
        release.stage_argo(self.root, self.expected, check=True)
        (cache / "rollback.yaml").write_text("unexpected")
        with self.assertRaisesRegex(SystemExit, "Unexpected Argo"):
            release.stage_argo(self.root, self.expected, check=True)
        (cache / "application-crd.yaml").unlink()
        with self.assertRaisesRegex(SystemExit, "Missing Argo"):
            release.stage_argo(self.root, self.expected, check=True)
        self.network.assert_not_called()

    def test_wrong_policy_stops_before_release_lock(self):
        self.sources[self.names.index(f"{OVERLAY}/kustomization.yaml")] = b"different policy"
        self.response.read.side_effect = self.sources
        with self.assertRaisesRegex(SystemExit, "network policies"):
            self.prepare()
        self.assertFalse(self.lock.exists())

    def check_network(self, cache, namespaces):
        project = yaml.safe_load((cache / "platform-network.yaml").read_text())
        app = yaml.safe_load((cache / "child-network-policy.yaml").read_text())
        cluster = yaml.safe_load((cache / "cluster.yaml").read_text())
        self.assertEqual(cluster["stringData"]["namespaces"], ",".join(["argocd", *namespaces]))
        self.assertEqual(cluster["stringData"]["clusterResources"], "false")
        self.assertEqual(project["metadata"]["name"], "platform-network")
        self.assertEqual(project["spec"]["sourceRepos"], [REPO])
        self.assertEqual(project["spec"]["clusterResourceBlacklist"], [{"group": "*", "kind": "*"}])
        self.assertEqual(project["spec"]["namespaceResourceWhitelist"],
                         [{"group": "networking.k8s.io", "kind": "NetworkPolicy"}])
        self.assertEqual(project["spec"]["destinations"], [
            {"namespace": ns, "server": "https://kubernetes.default.svc"} for ns in namespaces
        ])
        self.assertEqual(app["metadata"]["name"], "network-policy")
        self.assertEqual(app["metadata"]["labels"]["app.kubernetes.io/managed-by"], "kdp-bootstrap")
        spec = app["spec"]
        self.assertEqual(spec["project"], project["metadata"]["name"])
        self.assertEqual(spec["destination"], project["spec"]["destinations"][0])
        self.assertEqual(spec["source"], {
            "repoURL": REPO, "targetRevision": REVISION, "path": OVERLAY,
        })
        self.assertEqual(spec["syncPolicy"]["automated"], {"selfHeal": True, "prune": False})
        self.assertIn("FailOnSharedResource=true", spec["syncPolicy"]["syncOptions"])

    def test_scoped_project_and_release_a(self):
        self.fixture(postgres=True)
        for item in (f"{APP}/migrate.yaml", f"{OVERLAY}/postgres.yaml", "kubernetes-baseline/databases/postgres.yaml",
                     "kubernetes-baseline/databases/pg_hba.conf"):
            self.assertIn(item, self.names)
        lock = self.prepare()
        self.assertTrue(lock["postgres"])
        cache = self.argo_fixture()
        with redirect_stdout(io.StringIO()):
            release.stage_argo(self.root, lock)
        self.check_network(cache, ["app-dev", "data-dev"])
        project = yaml.safe_load((cache / "delivery.yaml").read_text())
        app = yaml.safe_load((cache / "child-orders.yaml").read_text())
        self.assertEqual(app["metadata"]["labels"]["app.kubernetes.io/managed-by"], "kdp-bootstrap")
        spec = app["spec"]
        self.assertEqual(spec["source"], {
            "repoURL": REPO, "targetRevision": REVISION, "path": "helm/charts/http-application",
            "helm": {"valueFiles": [VALUES, IMAGE]},
        })
        self.assertTrue(spec["syncPolicy"]["automated"]["selfHeal"])
        self.assertEqual(project["metadata"]["name"], spec["project"])
        self.assertEqual(project["spec"]["sourceRepos"], [REPO])
        self.assertEqual(project["spec"]["destinations"], [spec["destination"]])
        self.assertEqual(spec["destination"], {"namespace": "app-dev", "server": "https://kubernetes.default.svc"})
        self.assertEqual(project["spec"]["clusterResourceBlacklist"], [{"group": "*", "kind": "*"}])
        self.assertEqual(project["spec"]["namespaceResourceWhitelist"],
                         [{"group": "apps", "kind": "Deployment"}, {"group": "", "kind": "Service"},
                          {"group": "autoscaling", "kind": "HorizontalPodAutoscaler"}])

    def test_promotion_and_rollback_require_the_reviewed_source_then_only_change_values(self):
        self.fixture(candidate={"env": {"MODE": "preview"}})
        self.assertEqual(self.prepare()["candidate"], self.image)
        cache = self.argo_fixture()
        with redirect_stdout(io.StringIO()):
            release.stage_argo(self.root, self.expected)
        parent = yaml.safe_load((cache / "root.yaml").read_text())
        spec = parent["spec"]
        self.assertEqual(parent["metadata"]["name"], "kdp-root")
        self.assertEqual(spec["destination"]["namespace"], "argocd")
        self.assertEqual(spec["project"], "platform-root")
        self.assertEqual(spec["source"]["targetRevision"], REVISION)
        self.assertEqual(spec["source"]["repoURL"], REPO)
        self.assertEqual(spec["source"]["path"], release.ROOT_CHART)
        network, = release.children(spec["source"])
        self.assertNotIn("workload", spec["source"]["helm"]["valuesObject"])
        for name, values in (("deploy.yaml", [VALUES, IMAGE]), ("promote.yaml", [VALUES, IMAGE, CANDIDATE]),
                             ("rollback.yaml", [VALUES, IMAGE])):
            ops = yaml.safe_load((cache / name).read_text())
            self.assertEqual([op["op"] for op in ops], ["test"] * 4 + ["replace"])
            self.assertEqual({op["path"]: op["value"] for op in ops[:-1]}, {
                "/metadata/labels/app.kubernetes.io~1managed-by": "kdp-bootstrap",
                "/spec/project": spec["project"], "/spec/destination": spec["destination"],
                "/spec/source": spec["source"],
            })
            self.assertEqual(ops[-1]["path"], "/spec/source")
            spec["source"] = ops[-1]["value"]
            policy, service = release.children(spec["source"])
            self.assertEqual(policy, network)
            self.assertEqual(service["spec"]["source"]["helm"]["valueFiles"], values)

    def test_malformed_inputs_stop_before_network(self):
        for repo in (REPO[:-4], REPO + "?token=marker", "https://github.com/../demo.git",
                     "https://other.invalid/x/y.git"):
            with self.subTest(repo=repo), self.assertRaises(SystemExit):
                release.prepare(self.root, repo, "orders")
        self.head.return_value = "main"
        with self.assertRaises(SystemExit):
            self.prepare()
        self.network.assert_not_called()
        self.assertFalse(self.lock.exists())

    def test_both_images_require_a_digest_before_any_network_access(self):
        self.fixture(candidate={})
        for name in (f"{APP}/image.yaml", EXAMPLE):
            path = self.root.parent / name
            for image in [self.image.upper(), self.image[:-1], "ghcr.io/example/orders:latest",
                          self.image.replace("orders", "../orders"), None]:
                path.write_text(yaml.safe_dump({"image": image}))
                with self.subTest(file=name, image=image), self.assertRaises(SystemExit):
                    self.prepare()
            path.write_text(yaml.safe_dump({"image": self.image}))
        self.network.assert_not_called()
        self.assertFalse(self.lock.exists())

    def test_offline_lock_requires_exact_fields_current_revision_and_private_mode(self):
        self.runtime.mkdir(mode=0o700, parents=True)
        for invalid in [{}, [], {**self.expected, "extra": True}, {**self.expected, "revision": "2" * 40},
                        {**self.expected, "image": "latest"}, {**self.expected, "repo": None},
                        {**self.expected, "postgres": True}, {**self.expected, "candidate": self.image}]:
            self.lock.write_text(json.dumps(invalid))
            self.lock.chmod(0o600)
            with self.assertRaises(SystemExit):
                release.load(self.root)
        if os.name == "posix":
            self.lock.write_text(json.dumps(self.expected))
            self.lock.chmod(0o644)
            with self.assertRaises(SystemExit):
                release.load(self.root)
        self.network.assert_not_called()

    def test_verified_amd64_index_and_rejected_alternatives(self):
        for arch in ("arm64", "amd64"):
            index = {"schemaVersion": 2, "mediaType": release.INDEXES[1], "manifests": [
                {**DESCRIPTOR, "platform": {"os": "linux", "architecture": arch}},
            ]}
            body = json.dumps(index).encode()
            self.fixture(body=body)
            if arch == "arm64":
                with self.assertRaises(SystemExit):
                    self.prepare()
                self.assertFalse(self.lock.exists())
            else:
                self.assertEqual(self.prepare()["image"], reference(body))

    def test_pinned_and_tracked_releases_share_one_dev_image_and_never_use_prod(self):
        dev = self.root.parent / APP
        prod = dev.parent / "prod"
        prod.mkdir()
        (prod / "image.yaml").write_text("image: " + reference(b"prod"))

        self.assertEqual(release._binding(self.root, REPO, "orders"), self.expected)
        tracked = release._binding(self.root, REPO, "orders", track=True)
        self.assertEqual(tracked, self.expected | {"tracked": self.image})
        self.assertEqual(self.names.count(f"{APP}/image.yaml"), 1)
        self.assertCountEqual(release.sources(self.root, tracked), self.names)
        (dev / "image.yaml").unlink()
        for track in (False, True):
            with self.subTest(track=track), self.assertRaises(SystemExit):
                release._binding(self.root, REPO, "orders", track=track)

    def test_reject_ambiguous_or_overbroad_image_inputs_before_network(self):
        dev = self.root.parent / APP
        pin = {"image": self.image}
        for values, image in ((pin, pin), ({}, pin | {"env": {"UNEXPECTED": "value"}}), ({}, {})):
            (dev / "values.yaml").write_text(yaml.safe_dump(values))
            (dev / "image.yaml").write_text(yaml.safe_dump(image))
            for track in (False, True):
                with self.subTest(values=values, image=image, track=track), self.assertRaises(SystemExit):
                    release.prepare(self.root, REPO, "orders", track=track)
        self.network.assert_not_called()

    def test_multi_service_lock_rbac_and_dev_tracking(self):
        candidate = self.root.parent / EXAMPLE
        candidate.parent.mkdir(parents=True)
        candidate.write_text("image: " + reference(b"release-b"))
        catalog = "registry.example.org/catalog@" + DESCRIPTOR["digest"]
        lock = self.expected | {"tracked": self.image, "additional": {"catalog": catalog}}
        paths = release.sources(self.root, lock)
        self.assertNotIn(EXAMPLE, paths)
        self.assertIn("applications/catalog/dev/image.yaml", paths)
        for name in paths:
            path = self.root.parent / name
            if not path.exists():
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text("image: " + catalog if path.name == "image.yaml" else "{}")
        self.response.read.side_effect = [*((self.root.parent / n).read_bytes() for n in paths), TOKEN, self.body]
        self.assertEqual(release.prepare(self.root, REPO, "orders", ["catalog"], True), lock)
        self.assertEqual(release.load(self.root), lock)
        cache = self.argo_fixture()
        with redirect_stdout(io.StringIO()):
            release.stage_argo(self.root, lock)
        self.assertTrue((cache / "child-dev-image.yaml").exists())
        self.assertFalse((cache / "promote.yaml").exists())
        self.assertFalse((cache / "rollback.yaml").exists())
        grants = yaml.safe_load_all((cache / "app-dev-network.yaml").read_text())
        self.assertEqual([rule["resourceNames"] for grant in grants for rule in grant.get("rules", [])
                          if "resourceNames" in rule], [["client-to-http", "catalog-client-to-http"]])
        project = yaml.safe_load((cache / "platform-root.yaml").read_text())
        self.assertEqual([o["kind"] for o in project["spec"]["namespaceResourceWhitelist"]],
                         ["Application", "ApplicationSet"])
        (self.root.parent / APP / "image.yaml").write_text("image: ghcr.io/other/team@" + DESCRIPTOR["digest"])
        with self.assertRaises(SystemExit):
            release.load(self.root)

    def test_source_mismatch_registry_errors_and_digest_mismatch_leave_no_lock(self):
        for replies in ([b"mismatch"], [*self.sources, TOKEN, b'{}'], [*self.sources, b'{}'],
                        [*self.sources, TOKEN, OSError("anonymous-marker")]):
            self.response.read.side_effect = replies
            log = io.StringIO()
            with redirect_stdout(log), redirect_stderr(log), self.assertRaises(SystemExit) as exc:
                self.prepare()
            self.assertNotIn("anonymous-marker", str(exc.exception))
            self.assertEqual(log.getvalue(), "")
            self.assertFalse(self.lock.exists())

    def test_never_follow_registry_redirects(self):
        redirect = Mock(status=302)
        self.network.return_value.getresponse.side_effect = [self.response] * (len(self.sources) + 1) + [redirect]
        with self.assertRaises(SystemExit):
            self.prepare()
        redirect.read.assert_not_called()
        self.assertFalse(self.lock.exists())

    @patch("scripts.release.time.sleep")
    def test_retry_transient_failure_once(self, sleep):
        self.network.return_value.getresponse.side_effect = [
            TimeoutError(), *([self.response] * (len(self.sources) + 2))
        ]
        self.assertEqual(self.prepare(), self.expected)
        sleep.assert_called_once_with(1)
