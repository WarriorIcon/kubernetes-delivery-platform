"""Exercise PostgreSQL bootstrap without Kubernetes or cloud access."""

import base64
import io
import json
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
import subprocess
import tempfile
import unittest

import yaml

from scripts import database as db


IMAGE = "ghcr.io/example/go-url-shortener@sha256:" + "a" * 64


class Cluster:
    """Emulate just the kubectl operations used by database bootstrap."""

    def __init__(self):
        self.objects = {}
        self.commands = []
        self.fail_once = None
        self.replace_during_wait = False

    def __call__(self, *args, stdin=None):
        self.commands.append(args)
        _, ns, command, name, *rest = args
        if command == "get":
            if rest != ["--ignore-not-found", "-o", "json"]:
                raise AssertionError("Expected named resource lookup.")
            obj = self.objects.get((ns, name))
            return json.dumps(obj) if obj else ""
        if command == "create":
            if [name, *rest] != ["-f", "-", "-o", "name"]:
                raise AssertionError("Expected stdin only.")
            obj = json.loads(stdin)
            key = ns, obj["kind"].lower() + "/" + obj["metadata"]["name"]
            if key == self.fail_once:
                self.fail_once = None
                raise subprocess.CalledProcessError(1, args, stderr=stdin)
            if ns != obj["metadata"]["namespace"] or key in self.objects:
                raise AssertionError("Unexpected create.")
            self.objects[key] = obj
            if obj["kind"] == "StatefulSet":
                claim = obj["spec"]["volumeClaimTemplates"][0]
                claim["metadata"]["uid"] = "first-volume"
                claim["status"] = {"phase": "Bound"}
                self.objects[ns, "pvc/data-postgres-0"] = claim
        elif command == "wait":
            self.objects[ns, "job/migrate"]["status"] = {"conditions": [{"type": "Complete", "status": "True"}]}
            if self.replace_during_wait:
                self.objects[ns, "pvc/data-postgres-0"]["metadata"]["uid"] = "replacement-volume"
        elif command != "rollout":
            raise AssertionError("Unexpected command.")
        return ""


class DatabaseTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.private = Path(tmp.name) / "database"
        self.kube = Cluster()
        self.objects = self.kube.objects

    def test_manifest_contract(self):
        service, stateful = yaml.safe_load_all((db.SOURCE / "postgres.yaml").read_text())
        job = yaml.safe_load((db.SOURCE / "migrate.yaml").read_text())
        self.assertEqual(service["spec"]["clusterIP"], "None")
        self.assertEqual(service["spec"]["selector"], stateful["spec"]["selector"]["matchLabels"])
        self.assertEqual(stateful["spec"]["replicas"], 1)
        claim, = stateful["spec"]["volumeClaimTemplates"]
        self.assertEqual(claim["spec"]["storageClassName"], "standard-rwo")
        self.assertEqual(claim["spec"]["resources"]["requests"]["storage"], "10Gi")
        for workload, name, uid in ((stateful, "postgres", 999), (job, "migrate", 10001)):
            template = workload["spec"]["template"]
            self.assertEqual(template["metadata"]["labels"]["app.kubernetes.io/name"], name)
            spec = template["spec"]
            self.assertEqual(spec["serviceAccountName"], "runtime")
            self.assertFalse(spec["automountServiceAccountToken"])
            security = spec["securityContext"]
            self.assertTrue(security["runAsNonRoot"])
            self.assertEqual(security["runAsUser"], uid)
            self.assertEqual(security["fsGroup"], uid)
            self.assertEqual(security["seccompProfile"]["type"], "RuntimeDefault")
            container, = spec["containers"]
            self.assertTrue({"cpu", "memory"} <= container["resources"]["requests"].keys())
            self.assertFalse(container["securityContext"]["allowPrivilegeEscalation"])
            self.assertEqual(container["securityContext"]["capabilities"]["drop"], ["ALL"])
        pg = stateful["spec"]["template"]["spec"]
        postgres = pg["containers"][0]
        self.assertNotIn("command", postgres)
        self.assertIn("ssl=on", postgres["args"])
        self.assertRegex(postgres["image"], r"^postgres:17-bookworm@sha256:[0-9a-f]{64}$")
        self.assertIn("127.0.0.1", postgres["startupProbe"]["exec"]["command"])
        self.assertEqual(pg["volumes"][-1]["secret"]["defaultMode"], 0o440)
        projected = job["spec"]["template"]["spec"]["volumes"][0]["projected"]
        admin = projected["sources"][1]["secret"]["items"]
        self.assertEqual([k["key"] for k in admin], ["postgres_password"])

    def test_real_certificate_restricted_mounts_and_resume(self):
        db.bootstrap(self.kube, self.private, IMAGE)
        issuer = self.private / "identity"
        self.assertEqual({p.name for p in issuer.iterdir()}, set(db.FILES))
        for file in issuer.iterdir():
            self.assertEqual(file.stat().st_mode & 0o777, 0o600)
        subprocess.run(["openssl", "verify", "-CAfile", "ca.crt", "-verify_hostname",
                        "postgres.lab-dev-db.svc.cluster.local", "server.crt"], cwd=issuer,
                       check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        app = self.objects[db.APP, "secret/shortener-db"]
        self.assertTrue(app["immutable"])
        self.assertEqual(set(app["data"]), {"app_password", "ca.crt"})
        self.assertTrue(app["data"] == self.objects[db.DB, "secret/shortener-db"]["data"])
        server = self.objects[db.DB, "secret/postgres-server"]["data"]
        self.assertEqual(set(server), {"postgres_password", "server.key", "server.crt", "pg_hba.conf"})
        hba = base64.b64decode(server["pg_hba.conf"]).decode().splitlines()
        self.assertTrue(all(line.startswith("hostssl") for line in hba if line.startswith("host")))
        job = self.objects[db.DB, "job/migrate"]["spec"]["template"]["spec"]["containers"][0]
        self.assertEqual(job["image"], IMAGE)
        self.assertEqual(job["command"], ["/migrate"])
        env = {item["name"]: item["value"] for item in job["env"]}
        self.assertEqual(env["DATABASE_SSLMODE"], "verify-full")
        self.assertEqual(env["PGSSLROOTCERT"], "/run/secrets/ca.crt")
        self.assertEqual(env["DATABASE_HOST"], db.HOST)
        commands = self.kube.commands
        self.assertEqual([c[2] for c in commands if c[2] != "get"], ["create"] * 5 + ["rollout", "create", "wait"])
        for password in ("postgres_password", "app_password"):
            self.assertFalse((issuer / password).read_text() in str(commands))
        commands.clear()
        db.bootstrap(self.kube, self.private, IMAGE)
        self.assertFalse(any(c[2] == "create" for c in commands))

    def test_completed_migration_bound_to_current_volume_and_digest(self):
        db.bootstrap(self.kube, self.private, IMAGE)
        job = self.objects[db.DB, "job/migrate"]
        claim = self.objects[db.DB, "pvc/data-postgres-0"]
        self.assertEqual(job["metadata"]["annotations"][db.CLAIM_UID], claim["metadata"]["uid"])
        db.verify_migration(self.kube, IMAGE)
        self.kube.commands.clear()
        with self.assertRaisesRegex(SystemExit, "another digest"):
            db.verify_migration(self.kube, IMAGE[:-1] + "b")
        job["status"]["conditions"][0]["status"] = "False"
        with self.assertRaisesRegex(SystemExit, "not completed"):
            db.verify_migration(self.kube, IMAGE)
        job["status"]["conditions"][0]["status"] = "True"
        for phase, uid in (("Pending", "first-volume"), ("Bound", ""), ("Bound", "replacement-volume")):
            claim["status"]["phase"], claim["metadata"]["uid"] = phase, uid
            with self.subTest(phase=phase, uid=uid):
                with self.assertRaisesRegex(SystemExit, "claim"):
                    db.verify_migration(self.kube, IMAGE)
                with self.assertRaisesRegex(SystemExit, "claim"):
                    db.bootstrap(self.kube, self.private, IMAGE)
        claim["metadata"]["uid"] = "first-volume"
        del job["metadata"]["annotations"]
        with self.assertRaisesRegex(SystemExit, "claim"):
            db.verify_migration(self.kube, IMAGE)
        self.assertTrue(all(c[2] == "get" for c in self.kube.commands))

    def test_recheck_volume_after_migration_wait(self):
        self.kube.replace_during_wait = True
        with self.assertRaisesRegex(SystemExit, "current PostgreSQL claim"):
            db.bootstrap(self.kube, self.private, IMAGE)

    def test_interrupted_secret_creation_recovers_privately(self):
        self.kube.fail_once = db.APP, "secret/shortener-db"
        output = io.StringIO()
        with redirect_stdout(output), redirect_stderr(output), self.assertRaises(SystemExit) as caught:
            db.bootstrap(self.kube, self.private, IMAGE)
        self.assertEqual(output.getvalue(), "")
        self.assertEqual(str(caught.exception), "Could not verify or create the private database Secrets.")
        self.assertNotIn((db.DB, "statefulset/postgres"), self.objects)
        previous = self.objects[db.DB, "secret/shortener-db"]
        db.bootstrap(self.kube, self.private, IMAGE)
        self.assertTrue(previous["data"] == self.objects[db.APP, "secret/shortener-db"]["data"])

    def test_existing_claim_or_secret_cannot_trigger_generation(self):
        for key in ((db.DB, "pvc/data-postgres-0"), (db.APP, "secret/shortener-db")):
            self.objects.clear()
            self.objects[key] = {"metadata": {"labels": {db.OWNER: db.MANAGER}}}
            with self.assertRaisesRegex(SystemExit, "Restore the existing"):
                db.bootstrap(self.kube, self.private, IMAGE)
            self.assertFalse(self.private.exists())

    def test_mismatch_or_failed_job_stops_without_overwrites(self):
        db.bootstrap(self.kube, self.private, IMAGE)
        self.kube.commands.clear()
        with self.assertRaisesRegex(SystemExit, "another digest"):
            db.bootstrap(self.kube, self.private, IMAGE[:-1] + "b")
        job = self.objects[db.DB, "job/migrate"]
        job["status"] = {"conditions": [{"type": "Failed", "status": "True"}]}
        with self.assertRaisesRegex(SystemExit, "failed migration"):
            db.bootstrap(self.kube, self.private, IMAGE)
        del job["status"]
        self.objects[db.APP, "secret/shortener-db"]["data"] = {}
        with self.assertRaisesRegex(SystemExit, "Secret differ"):
            db.bootstrap(self.kube, self.private, IMAGE)
        self.assertTrue(all(c[2] == "get" for c in self.kube.commands))

    def test_forbid_unpinned_images_unowned_resources_and_git(self):
        with self.assertRaisesRegex(SystemExit, "digest"):
            db.bootstrap(self.kube, self.private, "ghcr.io/example/go-url-shortener:latest")
        self.assertFalse(self.kube.commands)
        self.objects[db.DB, "service/postgres"] = {"metadata": {}}
        with self.assertRaisesRegex(SystemExit, "adopt"):
            db.bootstrap(self.kube, self.private, IMAGE)
        self.objects.clear()
        (self.private.parent / ".git").mkdir()
        with self.assertRaisesRegex(SystemExit, "outside Git"):
            db.bootstrap(self.kube, self.private, IMAGE)
        self.assertFalse(self.private.exists())
