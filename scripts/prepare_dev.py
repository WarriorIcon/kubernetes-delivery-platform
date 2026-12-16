"""Export the committed dev deployment inputs into a new private directory."""

from io import BytesIO
import os
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory

LAYERS = ("foundation", "cluster", "platform", "cloud-run")
ROOTS = ("bootstrap/dev",) + tuple(f"live/dev/{layer}" for layer in LAYERS)
MODULES = ("project", "network", "gke-cluster", "kube-baseline", "cloud-run")
DIRECTORIES = ROOTS + tuple(f"modules/{name}" for name in MODULES)
SOURCE_DIRS = {f"infra/{directory}" for directory in DIRECTORIES}
SCRIPTS = ("dev.py", "identity.py", "gke_target.py")
DELIVERY = ("cluster_client.py", "database.py", "release.py", "retire.py")
UNEXPECTED = (".tf.json", ".tfvars", ".tfvars.json")


def _git(repo, *args, data=None):
    # Resolve the checkout explicitly, even when called from a Git hook.
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    try:
        return subprocess.check_output(
            ["git", "--no-replace-objects", *args], cwd=repo, input=data, env=env,
            stderr=subprocess.DEVNULL,
        )
    except (OSError, subprocess.CalledProcessError):
        raise SystemExit("Could not verify the Git checkout and its committed inputs.") from None


def _inputs(repo):
    """Map direct inputs to their private names. Never descend into tests or caches."""
    files = {f"scripts/{name}": name for name in SCRIPTS}
    files.update({f"scripts/{name}": f"scripts/{name}" for name in DELIVERY})
    deploy = repo / "deploy"
    if deploy.resolve() != deploy or not deploy.is_dir():
        raise SystemExit("Missing or linked deployment directory.")
    for path in deploy.rglob("*"):
        if path.is_symlink():
            raise SystemExit("Refusing linked deployment inputs.")
        if path.is_file() and path.suffix in (".yaml", ".conf", ".py"):
            name = path.relative_to(repo).as_posix()
            files[name] = name
    files["scripts/prepare_dev.py"] = None  # Verify this exporter but keep it out of the private run.
    files["infra/bootstrap/dev/terraform.tfvars.example"] = "bootstrap/dev/terraform.tfvars"
    for directory in DIRECTORIES:
        source = repo / "infra" / directory
        if not source.is_dir() or source.resolve() != source:
            raise SystemExit(f"Missing or linked Terraform directory in {directory}.")
        for path in source.iterdir():
            if path.name.endswith(("override.tf", *UNEXPECTED)):
                raise SystemExit(f"Unexpected Terraform input in {directory}.")
            if path.suffix == ".tf":
                files[f"infra/{directory}/{path.name}"] = f"{directory}/{path.name}"
    for directory in ROOTS:
        for name in (".terraform.lock.hcl", "backend.tf"):
            files[f"infra/{directory}/{name}"] = f"{directory}/{name}"
    files["infra/bootstrap/dev/backend.tf"] = "bootstrap/dev/backend.tf.pending"
    return files


def _committed_blobs(repo, commit, files):
    def selected(name):
        # Include tracked Terraform files missing from the checkout, even with skip-worktree set.
        directory, _, filename = name.rpartition("/")
        return name in files or (name.startswith("deploy/") and name.endswith((".yaml", ".conf", ".py"))) or (
            directory in SOURCE_DIRS and filename.endswith((".tf", *UNEXPECTED)))

    # Check both the index and checkout. A staged change may have been undone on disk.
    for flags in (("--cached",), ()):
        changed = _git(repo, "diff", *flags, "--no-renames", "--name-only", "-z", commit, "--", "infra", "scripts", "deploy")
        if any(selected(name) for name in os.fsdecode(changed).split("\0")):
            raise SystemExit("Commit or restore deployment input changes before preparing dev.")

    blobs = {}
    tree = _git(repo, "ls-tree", "-r", "-z", commit, "--", "infra", "scripts", "deploy")
    for record in tree.split(b"\0"):
        if not record:
            continue
        header, name = record.split(b"\t", 1)
        path = os.fsdecode(name)
        if selected(path):
            mode, kind, oid = header.split()
            if mode not in (b"100644", b"100755") or kind != b"blob":
                raise SystemExit("Deployment inputs must be regular committed files.")
            blobs[path] = oid
    if blobs.keys() != files.keys():
        raise SystemExit("Missing or untracked deployment input. Check the committed files.")
    return blobs


def _snapshot(repo):
    if not (repo / ".git").exists():
        raise SystemExit("Prepare dev from the platform Git checkout.")
    commit = _git(repo, "rev-parse", "--verify", "HEAD^{commit}").decode().strip()
    files = _inputs(repo)
    blobs = _committed_blobs(repo, commit, files)

    # Read raw blobs by object ID so Git filters and working tree files cannot supply content.
    request = b"\n".join(blobs.values()) + b"\n"
    data = BytesIO(_git(repo, "cat-file", "--batch", data=request))
    snapshot = {}
    for name, oid in blobs.items():
        actual, kind, size = data.readline().split()
        content = data.read(int(size))
        if actual != oid or kind != b"blob" or data.read(1) != b"\n":
            raise SystemExit("Could not read the committed deployment inputs.")
        path = repo / name
        if path.resolve() != path or not path.is_file() or path.read_bytes() != content:
            raise SystemExit("Expected regular deployment inputs matching HEAD.")
        if files[name] is not None:
            snapshot[files[name]] = content
    snapshot["SOURCE_COMMIT"] = (commit + "\n").encode()
    return snapshot


def prepare(repo, destination):
    """Create a fresh private copy. Never replace an older deployment or its state."""
    destination = Path(destination).absolute()
    if destination.exists() or destination.is_symlink():
        raise SystemExit("Private directory exists. Resume it or review the upgrade procedure.")
    if any(p.is_symlink() or (p / ".git").exists() for p in destination.parents):
        raise SystemExit("Choose an unlinked home directory outside Git.")
    previous = destination.parent / "bootstrap"
    if (previous / "backend.tf").exists() or any(previous.glob("*.tfstate*")) or any(previous.glob("*.tfplan")):
        raise SystemExit("An older bootstrap exists. Inspect its state before preparing another copy.")
    snapshot = _snapshot(Path(repo).resolve())
    old_mask = os.umask(0o077)
    try:
        destination.parent.mkdir(parents=True, exist_ok=True)
        with TemporaryDirectory(dir=destination.parent) as tmp:
            root = Path(tmp) / "infra"
            for relative, content in snapshot.items():
                target = root / relative
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes(content)
            root.rename(destination)
    finally:
        os.umask(old_mask)
    print("Private source ready. Edit", destination / "bootstrap/dev/terraform.tfvars")


if __name__ == "__main__":
    prepare(Path(__file__).resolve().parents[1], Path.home() / ".local/share/kdp/dev/infra")
