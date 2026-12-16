"""Exercise the source export using disposable local Git repositories."""

import os
from pathlib import Path
import shutil
import stat
import subprocess
import tempfile
import unittest

from scripts import prepare_dev

REPO = Path(__file__).resolve().parents[1]


def git(repo, *args):
    # Ignore inherited indexes, credentials, hooks, signing and global ignore rules.
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    env.update(GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL=os.devnull)
    return subprocess.check_output([
        "git", "-c", "user.name=Fixture", "-c", "user.email=fixture@example.invalid",
        "-c", "core.autocrlf=false", *args,
    ], cwd=repo, env=env)


def create_repo(path):
    """Seed an empty temporary directory with the current deployment sources."""
    repo = Path(path)
    repo.mkdir(parents=True, exist_ok=True)
    if any(repo.iterdir()):
        raise ValueError("Expected an empty fixture directory.")
    git(repo, "init", "-q", "-b", "main")
    sources = [REPO / ".gitignore", REPO / "infra/bootstrap/dev/terraform.tfvars.example"]
    sources.extend(REPO / "scripts" / name for name in ("prepare_dev.py", "dev.py", "identity.py", "gke_target.py"))
    sources.extend(REPO / "scripts" / name for name in prepare_dev.DELIVERY)
    sources.extend(p for p in (REPO / "deploy").rglob("*") if p.suffix in (".yaml", ".conf", ".py"))
    for directory in prepare_dev.DIRECTORIES:
        source = REPO / "infra" / directory
        sources.extend(p for p in source.glob("*.tf") if not p.name.endswith("override.tf"))
        if directory in prepare_dev.ROOTS:
            sources.append(source / ".terraform.lock.hcl")
    for source in sources:
        target = repo / source.relative_to(REPO)
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(source, target)
    git(repo, "add", "--", ".gitignore", "infra", "scripts", "deploy")
    git(repo, "commit", "-qm", "Fixture deployment inputs")
    return repo


class PreparationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        tmp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(tmp.cleanup)
        cls.seed = create_repo(Path(tmp.name) / "seed")

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.repo = shutil.copytree(self.seed, Path(tmp.name) / "repo")
        self.destination = Path(tmp.name) / "dev/infra"
        self.bootstrap = self.repo / "infra/bootstrap/dev"

    def assert_refused(self):
        with self.assertRaises(SystemExit):
            prepare_dev.prepare(self.repo, self.destination)
        self.assertFalse(self.destination.exists())

    def test_exact_private_snapshot_and_no_refresh(self):
        for name in (".terraform/provider", ".terraform/modules/cache/main.tf", "terraform.tfstate",
                     "tests/mock.tftest.hcl", "tests/fixture/main.tf", "saved.tfplan"):
            path = self.bootstrap / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text("excluded")
        git(self.repo, "add", "--", "infra/bootstrap/dev/tests")
        git(self.repo, "commit", "-qm", "Include a nested Terraform test fixture")
        prepare_dev.prepare(self.repo, self.destination)
        expected = {"SOURCE_COMMIT": git(self.repo, "rev-parse", "HEAD")}
        for directory in prepare_dev.DIRECTORIES:
            source = self.repo / "infra" / directory
            for original in source.glob("*.tf"):
                expected[f"{directory}/{original.name}"] = original.read_bytes()
        for directory in prepare_dev.ROOTS:
            name = f"{directory}/.terraform.lock.hcl"
            expected[name] = (self.repo / "infra" / name).read_bytes()
        expected["bootstrap/dev/backend.tf.pending"] = expected.pop("bootstrap/dev/backend.tf")
        expected["bootstrap/dev/terraform.tfvars"] = (self.bootstrap / "terraform.tfvars.example").read_bytes()
        for name in ("dev.py", "identity.py", "gke_target.py"):
            expected[name] = (self.repo / "scripts" / name).read_bytes()
        for name in ("cluster_client.py", "database.py", "release.py", "retire.py"):
            expected["scripts/" + name] = (self.repo / "scripts" / name).read_bytes()
        for src in (self.repo / "deploy").rglob("*"):
            if src.is_file():
                expected[src.relative_to(self.repo).as_posix()] = src.read_bytes()
        paths = list(self.destination.rglob("*"))
        self.assertEqual({p.relative_to(self.destination).as_posix() for p in paths if p.is_file()}, set(expected))
        for name, content in expected.items():
            self.assertTrue((self.destination / name).read_bytes() == content, name)
        if os.name == "posix":
            for path in [self.destination, *paths]:
                self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o700 if path.is_dir() else 0o600)
        private = self.destination / "bootstrap/dev/terraform.tfvars"
        private.write_text("operator input")
        with self.assertRaises(SystemExit):
            prepare_dev.prepare(self.repo, self.destination)
        self.assertEqual(private.read_text(), "operator input")

    def test_stray_or_ignored_terraform_files(self):
        for name in ("extra.tf", "extra.tf.json", "override.tf", "local_override.tf.json",
                     "upstream.auto.tfvars.json", "terraform.tfvars"):
            with self.subTest(name=name):
                path = self.repo / "infra/modules/network" / name
                path.touch()
                self.assert_refused()
                path.unlink()

    def test_unreviewed_kubernetes_input_stops_export(self):
        (self.repo / "deploy/shortener/a/override.yaml").touch()
        self.assert_refused()

    def test_dirty_inputs_and_deleted_file(self):
        for path in (self.repo / "scripts/release.py", self.repo / "deploy/argocd/upstream.yaml",
                     self.repo / "deploy/argocd/project.yaml",
                     self.bootstrap / "main.tf", self.bootstrap / ".terraform.lock.hcl",
                     self.bootstrap / "terraform.tfvars.example", self.repo / "scripts/dev.py"):
            with self.subTest(name=path.name):
                original = path.read_bytes()
                path.write_bytes(original + b"# uncommitted\n")
                self.assert_refused()
                path.write_bytes(original)
        (self.bootstrap / "budget.tf").unlink()
        self.assert_refused()

    def test_staged_change_with_clean_working_file(self):
        path = self.repo / "scripts/identity.py"
        original = path.read_bytes()
        path.write_bytes(original + b"# staged\n")
        git(self.repo, "add", "--", "scripts/identity.py")
        path.write_bytes(original)
        self.assert_refused()

    def test_missing_file_hidden_from_git_diff(self):
        git(self.repo, "update-index", "--skip-worktree", "infra/bootstrap/dev/budget.tf")
        (self.bootstrap / "budget.tf").unlink()
        self.assert_refused()

    def test_committed_override(self):
        (self.bootstrap / "local_override.tf").touch()
        git(self.repo, "add", "-f", "--", "infra/bootstrap/dev/local_override.tf")
        git(self.repo, "commit", "-qm", "Include an ignored override")
        self.assert_refused()

    def test_old_bootstrap_is_preserved(self):
        old = self.destination.parent / "bootstrap"
        old.mkdir(parents=True)
        for name in ("backend.tf", "terraform.tfstate.backup", "saved.tfplan"):
            with self.subTest(name=name):
                marker = old / name
                marker.write_text("old deployment")
                self.assert_refused()
                self.assertEqual(marker.read_text(), "old deployment")
                marker.unlink()

    def test_refuse_destination_in_git(self):
        with self.assertRaises(SystemExit):
            prepare_dev.prepare(self.repo, self.repo / "private")
        self.assertFalse((self.repo / "private").exists())

    @unittest.skipUnless(os.name == "posix", "WSL symlink behavior")
    def test_refuse_symlink_into_checkout(self):
        self.destination.parent.symlink_to(self.repo, target_is_directory=True)
        with self.assertRaises(SystemExit):
            prepare_dev.prepare(self.repo, self.destination.parent / "other")
        self.assertFalse((self.repo / "other").exists())

    @unittest.skipUnless(os.name == "posix", "WSL symlink behavior")
    def test_refuse_committed_symlink(self):
        link = self.bootstrap / "link.tf"
        link.symlink_to("main.tf")
        git(self.repo, "add", "--", "infra/bootstrap/dev/link.tf")
        git(self.repo, "commit", "-qm", "Include a linked input")
        self.assert_refused()
