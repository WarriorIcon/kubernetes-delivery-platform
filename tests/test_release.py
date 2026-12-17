"""Test release locks and anonymous registry access without network or credentials."""

from contextlib import redirect_stderr, redirect_stdout
from hashlib import sha256
import io
import json
import os
from pathlib import Path
import shutil
import tempfile
import unittest
from unittest.mock import Mock, patch

import yaml

from scripts import release


REPO = "https://github.com/example-owner/demo-platform.git"
REVISION = "1" * 40
PACKAGE = "example-owner/go-url-shortener"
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
        self.sources = []
        for name in release.SOURCES:
            path = self.root.parent / "deploy/shortener" / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(name)
            self.sources.append(path.read_bytes())
        policy = self.root.parent / release.POLICY_DIR / "url-shortener.yaml"
        policy.parent.mkdir(parents=True)
        policy.write_bytes(b"shortener rules")
        self.sources.append(policy.read_bytes())
        self.body = json.dumps(MANIFEST).encode()
        self.image = reference(self.body)
        self.expected = {"repo": REPO, "image": self.image, "revision": REVISION}
        network = patch("scripts.release.http.client.HTTPSConnection")
        self.network = network.start()
        self.addCleanup(network.stop)
        self.response = self.network.return_value.getresponse.return_value
        self.response.status = 200
        self.response.read.side_effect = [*self.sources, TOKEN, self.body]

    def test_separate_checkouts_never_reuse_a_release_lock(self):
        release.prepare(self.root, REPO, self.image)
        other = self.root.parent.parent / "other/infra"
        other.mkdir(parents=True)
        self.assertNotEqual(self.runtime, release.private_dir(other.parent))
        with self.assertRaisesRegex(SystemExit, "release.json"):
            release.load(other)

    def test_anonymous_verification_and_offline_load(self):
        (self.root.parent / "deploy/shortener/unrelated.yaml").touch()
        self.assertEqual(release.prepare(self.root, REPO, self.image), self.expected)
        self.assertEqual(self.head.call_args.args[0], ["git", "rev-parse", "--verify", "HEAD^{commit}"])
        self.assertEqual(self.head.call_args.kwargs["cwd"], self.root.parent)
        self.assertFalse(list(self.root.parent.rglob("release.json")))
        if os.name == "posix":
            self.assertEqual(self.lock.stat().st_mode & 0o777, 0o600)
            self.assertEqual(self.runtime.stat().st_mode & 0o777, 0o700)
        self.assertEqual(json.loads(self.lock.read_bytes()), self.expected)
        calls = self.network.return_value.request.call_args_list
        self.assertEqual(len(calls), len(self.sources) + 2)
        for call, name in zip(calls[:-3], release.SOURCES, strict=True):
            self.assertEqual(call.args, ("GET", f"/example-owner/demo-platform/{REVISION}/deploy/shortener/{name}"))
        self.assertEqual(calls[-3].args, ("GET", f"/example-owner/demo-platform/{REVISION}/deploy/platform/network-policies/url-shortener.yaml"))
        self.assertIn("scope=repository%3Aexample-owner%2Fgo-url-shortener%3Apull", calls[-2].args[1])
        self.assertTrue(all("Authorization" not in call.kwargs["headers"] for call in calls[:-1]))
        self.assertEqual(calls[-1].args[1], f"/v2/{PACKAGE}/manifests/{self.image.split('@')[1]}")
        self.assertEqual(calls[-1].kwargs["headers"]["Authorization"], "Bearer anonymous-marker")
        self.assertEqual([c.args[0] for c in self.network.call_args_list],
                         ["raw.githubusercontent.com"] * len(self.sources) + ["ghcr.io", "ghcr.io"])
        self.network.reset_mock()
        self.assertEqual(release.load(self.root), self.expected)
        self.network.assert_not_called()

    def test_existing_release_cannot_be_rebound(self):
        release.prepare(self.root, REPO, self.image)
        before = self.lock.stat()
        self.response.read.side_effect = [*self.sources, TOKEN, self.body]
        release.prepare(self.root, REPO, self.image)
        self.assertEqual(self.lock.stat().st_mtime_ns, before.st_mtime_ns)
        self.network.reset_mock()
        with self.assertRaises(SystemExit):
            release.prepare(self.root, REPO, reference(b"other"))
        self.assertEqual(release.load(self.root), self.expected)
        self.head.return_value = "2" * 40
        with self.assertRaises(SystemExit):
            release.prepare(self.root, REPO, self.image)
        self.network.assert_not_called()
        self.assertEqual(json.loads(self.lock.read_bytes()), self.expected)

    def test_changed_checkout_during_verification_leaves_no_lock(self):
        self.head.side_effect = [REVISION, "2" * 40]
        with self.assertRaisesRegex(SystemExit, "HEAD changed"):
            release.prepare(self.root, REPO, self.image)
        self.assertFalse(self.lock.exists())

    @unittest.skipUnless(os.name == "posix", "Linux filesystem permissions and links")
    def test_refuses_linked_or_shared_runtime_before_contacting_github(self):
        self.runtime.parent.mkdir(parents=True)
        self.runtime.symlink_to(self.root)
        with self.assertRaises(SystemExit):
            release.prepare(self.root, REPO, self.image)
        self.runtime.unlink()
        self.runtime.mkdir()
        self.runtime.chmod(0o755)
        with self.assertRaises(SystemExit):
            release.prepare(self.root, REPO, self.image)
        self.network.assert_not_called()
        self.assertFalse(self.lock.exists())

    def argo_fixture(self):
        source = self.root.parent / "deploy/argocd"
        shutil.copytree(Path(__file__).resolve().parents[1] / "deploy/argocd", source)
        pins = yaml.safe_load((source / "upstream.yaml").read_text())
        names = ["crds/application-crd.yaml", "crds/applicationset-crd.yaml",
                 "crds/appproject-crd.yaml"]
        self.assertCountEqual(pins["sha256"], names)
        pins["sha256"] = {name: sha256(name.encode()).hexdigest() for name in names}
        (source / "upstream.yaml").write_text(yaml.safe_dump(pins))
        self.response.read.side_effect = [name.encode() for name in sorted(names)]
        return self.runtime / "argo-install"

    def test_unverified_argo_download_does_not_stage_an_install(self):
        cache = self.argo_fixture()
        self.response.read.side_effect = [b"mismatch"]
        with self.assertRaisesRegex(SystemExit, "checksum"):
            release.stage_argo(self.root, self.expected)
        self.assertFalse(cache.exists())

    def test_stateless_chart_uses_git_values_with_no_shortener_dependency(self):
        chart = self.root.parent / "deploy/http-service"
        shutil.copytree(Path(__file__).resolve().parents[1] / "deploy/http-service", chart)
        self.assertCountEqual([p.relative_to(chart).as_posix() for p in chart.rglob("*") if p.is_file()],
                              release.HTTP_SOURCES)
        policy = self.root.parent / release.POLICY_DIR / "http-service.yaml"
        policy.write_bytes(b"HTTP rules")
        self.response.read.side_effect = [(chart / name).read_bytes() for name in release.HTTP_SOURCES] + [policy.read_bytes()]
        lock = release.prepare(self.root, REPO, None, "http-service")
        self.assertEqual(lock, {"repo": REPO, "revision": REVISION, "workload": "http-service"})
        self.assertEqual(release.load(self.root), lock)
        self.assertEqual({c.args[0] for c in self.network.call_args_list}, {"raw.githubusercontent.com"})
        with self.assertRaises(SystemExit):
            release.prepare(self.root, REPO, self.image)
        cache = self.argo_fixture()
        with redirect_stdout(io.StringIO()):
            release.stage_argo(self.root, lock)
        release.stage_argo(self.root, lock, check=True)
        app = yaml.safe_load((cache / "application.yaml").read_text())
        self.check_network(cache, "http-service", ["lab-dev"])
        self.assertEqual(app["metadata"]["name"], "http-service")
        git = app["spec"]["source"]
        self.assertEqual(git, {"repoURL": REPO, "targetRevision": REVISION, "path": "deploy/http-service",
                               "helm": {"valueFiles": ["values.yaml"]}})
        for filename, value in (("promote.yaml", "release-b.yaml"), ("rollback.yaml", "values.yaml")):
            ops = yaml.safe_load((cache / filename).read_text())
            self.assertEqual(ops[-2], {"op": "test", "path": "/spec/source", "value": git})
            self.assertEqual(ops[-1], {"op": "replace", "path": "/spec/source/helm/valueFiles", "value": [value]})
            git["helm"]["valueFiles"] = [value]

    def test_unknown_workload_rejected_before_network(self):
        with self.assertRaises(SystemExit):
            release.prepare(self.root, REPO, self.image, "../other")
        self.network.assert_not_called()

    def test_stage_and_recheck_without_overwriting(self):
        cache = self.argo_fixture()
        with redirect_stdout(io.StringIO()):
            release.stage_argo(self.root, self.expected)
            release.stage_argo(self.root, self.expected)  # Reuse the three verified CRDs.
        checks = (cache / "SHA256SUMS").read_text().splitlines()
        self.assertEqual(len(checks), 10)
        for check in checks:
            digest, name = check.split()
            self.assertEqual(sha256((cache / name).read_bytes()).hexdigest(), digest)
        path = cache / "application.yaml"
        path.write_text("manual change")
        with self.assertRaisesRegex(SystemExit, "Unexpected changes"):
            release.stage_argo(self.root, self.expected)
        self.assertEqual(path.read_text(), "manual change")

    def test_check_rejects_changed_or_missing_manifests_without_fetching(self):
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
        self.response.read.side_effect = [*self.sources[:-1], b"different policy"]
        with self.assertRaisesRegex(SystemExit, "network policies"):
            release.prepare(self.root, REPO, self.image)
        self.assertFalse(self.lock.exists())

    def check_network(self, cache, workload, namespaces):
        project = yaml.safe_load((cache / "network-project.yaml").read_text())
        app = yaml.safe_load((cache / "network-application.yaml").read_text())
        cluster = yaml.safe_load((cache / "cluster.yaml").read_text())
        self.assertEqual(cluster["stringData"]["namespaces"], ",".join(namespaces))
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
            "repoURL": REPO, "targetRevision": REVISION, "path": "deploy/platform/network-policies",
            "directory": {"include": workload + ".yaml"},
        })
        self.assertEqual(spec["syncPolicy"]["automated"], {"selfHeal": True, "prune": False})
        self.assertIn("FailOnSharedResource=true", spec["syncPolicy"]["syncOptions"])

    def test_scoped_project_and_release_a(self):
        cache = self.argo_fixture()
        with redirect_stdout(io.StringIO()):
            release.stage_argo(self.root, self.expected)
        self.check_network(cache, "url-shortener", ["lab-dev", "lab-dev-db"])
        project = yaml.safe_load((cache / "project.yaml").read_text())
        app = yaml.safe_load((cache / "application.yaml").read_text())
        self.assertEqual(app["metadata"]["labels"]["app.kubernetes.io/managed-by"], "kdp-bootstrap")
        spec = app["spec"]
        self.assertEqual(spec["source"], {
            "repoURL": REPO, "targetRevision": REVISION, "path": "deploy/shortener/a",
            "kustomize": {"images": ["shortener.invalid/required-digest=" + self.image]},
        })
        self.assertTrue(spec["syncPolicy"]["automated"]["selfHeal"])
        self.assertEqual(project["metadata"]["name"], spec["project"])
        self.assertEqual(project["spec"]["sourceRepos"], [REPO])
        self.assertEqual(project["spec"]["destinations"], [spec["destination"]])
        self.assertEqual(spec["destination"], {"namespace": "lab-dev", "server": "https://kubernetes.default.svc"})
        self.assertEqual(project["spec"]["clusterResourceBlacklist"], [{"group": "*", "kind": "*"}])
        self.assertEqual(project["spec"]["namespaceResourceWhitelist"],
                         [{"group": "apps", "kind": "Deployment"}, {"group": "", "kind": "Service"},
                          {"group": "autoscaling", "kind": "HorizontalPodAutoscaler"}])

    def test_promotion_and_rollback_require_the_reviewed_source_then_only_change_path(self):
        cache = self.argo_fixture()
        with redirect_stdout(io.StringIO()):
            release.stage_argo(self.root, self.expected)
        spec = yaml.safe_load((cache / "application.yaml").read_text())["spec"]
        for name, phase in (("promote.yaml", "b"), ("rollback.yaml", "a")):
            ops = yaml.safe_load((cache / name).read_text())
            self.assertEqual([op["op"] for op in ops], ["test"] * 4 + ["replace"])
            self.assertEqual({op["path"]: op["value"] for op in ops[:-1]}, {
                "/metadata/labels/app.kubernetes.io~1managed-by": "kdp-bootstrap",
                "/spec/project": spec["project"], "/spec/destination": spec["destination"],
                "/spec/source": spec["source"],
            })
            self.assertEqual(ops[-1]["path"], "/spec/source/path")
            self.assertEqual(ops[-1]["value"], "deploy/shortener/" + phase)
            spec["source"]["path"] = ops[-1]["value"]

    def test_malformed_inputs_stop_before_network(self):
        for repo, image in [
            (REPO[:-4], self.image), (REPO + "?token=marker", self.image),
            ("https://github.com/../demo.git", self.image), ("https://other.invalid/x/y.git", self.image),
            (REPO, self.image.replace("shortener", "anything")), (REPO, self.image.upper()),
            (REPO, self.image[:-1]), (REPO, "ghcr.io/example/go-url-shortener:latest"),
        ]:
            with self.subTest(repo=repo), self.assertRaises(SystemExit):
                release.prepare(self.root, repo, image)
        self.head.return_value = "main"
        with self.assertRaises(SystemExit):
            release.prepare(self.root, REPO, self.image)
        self.network.assert_not_called()
        self.assertFalse(self.lock.exists())

    def test_offline_lock_requires_exact_fields_current_revision_and_private_mode(self):
        self.runtime.mkdir(mode=0o700, parents=True)
        for invalid in [{}, [], {**self.expected, "extra": True}, {**self.expected, "revision": "2" * 40},
                        {**self.expected, "image": "latest"}, {**self.expected, "repo": None}]:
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
            self.response.read.side_effect = [*self.sources, TOKEN, body]
            if arch == "arm64":
                with self.assertRaises(SystemExit):
                    release.prepare(self.root, REPO, reference(body))
                self.assertFalse(self.lock.exists())
            else:
                self.assertEqual(release.prepare(self.root, REPO, reference(body))["image"], reference(body))

    def test_source_mismatch_registry_errors_and_digest_mismatch_leave_no_lock(self):
        for replies in ([b"mismatch"], [*self.sources, TOKEN, b'{}'], [*self.sources, b'{}'],
                        [*self.sources, TOKEN, OSError("anonymous-marker")]):
            self.response.read.side_effect = replies
            log = io.StringIO()
            with redirect_stdout(log), redirect_stderr(log), self.assertRaises(SystemExit) as exc:
                release.prepare(self.root, REPO, self.image)
            self.assertNotIn("anonymous-marker", str(exc.exception))
            self.assertEqual(log.getvalue(), "")
            self.assertFalse(self.lock.exists())

    def test_never_follow_registry_redirects(self):
        redirect = Mock(status=302)
        self.network.return_value.getresponse.side_effect = [self.response] * (len(self.sources) + 1) + [redirect]
        with self.assertRaises(SystemExit):
            release.prepare(self.root, REPO, self.image)
        redirect.read.assert_not_called()
        self.assertFalse(self.lock.exists())

    @patch("scripts.release.time.sleep")
    def test_retry_transient_failure_once(self, sleep):
        self.network.return_value.getresponse.side_effect = [
            TimeoutError(), *([self.response] * (len(self.sources) + 2))
        ]
        self.assertEqual(release.prepare(self.root, REPO, self.image), self.expected)
        sleep.assert_called_once_with(1)
