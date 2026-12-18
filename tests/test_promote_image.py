"""Exercise image selection, GitHub writes and merge gates without any network."""

from base64 import b64decode
from contextlib import ExitStack
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import yaml

from scripts import promote_image as promotion

DIGEST = "sha256:" + "a" * 64
LINE = f"image: {promotion.IMAGE}@{DIGEST}\n"
RELEASE = dict(head_repository={"full_name": promotion.APP}, event="workflow_dispatch",
               display_title=f"Shortener image · verify-public · main {DIGEST}", head_branch="main",
               path=".github/workflows/release.yml", id=17, run_attempt=2, conclusion="success")
JOB = {"jobs": [{"name": "verify-public", "conclusion": "success"}]}


PR = {"state": "open", "draft": False, "changed_files": 1, "base": {"ref": "main", "sha": "base", "repo": {"full_name": promotion.PLATFORM}},
      "head": {"ref": f"promotion/dev-{DIGEST[7:]}", "sha": "candidate", "repo": {"full_name": promotion.PLATFORM}}}


class ImagePromotion(unittest.TestCase):
    def setUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        stack.enter_context(patch("builtins.print"))
        self.folder = Path(stack.enter_context(TemporaryDirectory()))
        stack.enter_context(patch.object(promotion, "IMAGES", self.folder))
        stack.enter_context(patch.dict(os.environ, TARGET="dev", DIGEST="", GITHUB_SHA="base", AUTO_MERGE_DEV="enabled"))
        stack.enter_context(patch.object(promotion.time, "sleep"))
        self.original_api = promotion.api
        self.api = stack.enter_context(patch.object(promotion, "api"))
        self.dev = self.folder / "dev/image.yaml"
        self.prod = self.folder / "prod/image.yaml"
        self.dev.parent.mkdir()
        self.prod.parent.mkdir()
        self.dev.write_text(LINE.replace("a" * 64, "b" * 64))

    def proposal(self, parent="base"):
        return [{"workflow_runs": [RELEASE]}, JOB, [], [], {"sha": "old"},
                {}, {"commit": {"sha": "candidate", "parents": [{"sha": parent}]}},
                {"number": 4, "html_url": "https://example.invalid/pr"}]

    def test_dev_with_auto_merge(self):
        verified = dict(head_branch=f"promotion/dev-{DIGEST[7:]}", head_sha="candidate",
                        head_repository={"full_name": promotion.PLATFORM}, conclusion="success")
        self.api.side_effect = self.proposal() + [{"workflow_runs": [verified]}, {"object": {"sha": "base"}}, PR,
                                                  {"merged": True}]
        promotion.main()
        calls = self.api.call_args_list
        self.assertIn("/runs/17/attempts/2/jobs", calls[1].args[0])
        self.assertEqual(calls[6].args, (f"{promotion.DEST}/contents/{self.dev}", "PUT"))
        self.assertEqual(b64decode(calls[6].kwargs["content"]).decode(), LINE)
        self.api.assert_called_with(f"{promotion.DEST}/pulls/4/merge", "PUT", sha="candidate", merge_method="squash")

    def test_retargeted_pr_cannot_authorize_a_merge(self):
        verified = dict(head_branch=PR["head"]["ref"], head_sha="candidate",
                        head_repository={"full_name": promotion.PLATFORM}, conclusion="success")
        for change in ({"base": {"ref": "production"}}, {"draft": True}, {"changed_files": 2},
                       {"head": {**PR["head"], "sha": "updated"}}):
            self.api.side_effect = self.proposal() + [{"workflow_runs": [verified]}, {"object": {"sha": "base"}}, PR | change]
            with self.assertRaisesRegex(SystemExit, "PR changed"):
                promotion.main()
            self.assertTrue(self.api.call_args.args[0].endswith("/pulls/4"))

    def test_production_requires_dev_selection_and_stops_at_a_pr(self):
        os.environ.update(TARGET="production", DIGEST=DIGEST)
        with self.assertRaises(SystemExit):
            promotion.main()
        self.api.assert_not_called()
        self.dev.write_text(LINE)
        self.prod.write_text("old")
        self.api.side_effect = self.proposal()
        promotion.main()
        change = self.api.call_args_list[6]
        self.assertEqual(change.args, (f"{promotion.DEST}/contents/{self.prod}", "PUT"))
        self.assertEqual(b64decode(change.kwargs["content"]).decode(), self.dev.read_text())
        self.assertTrue(self.api.call_args.args[0].endswith("/pulls"))

    def test_rejected_or_reverted_candidate_is_not_reopened(self):
        self.api.side_effect = [{"workflow_runs": [RELEASE]}, JOB, [{"state": "closed"}]]
        promotion.main()
        self.assertIn("state=all", self.api.call_args.args[0])

    def test_foreign_source_missing_verification_or_branch_edit_stops_promotion(self):
        for values in [[{"workflow_runs": [dict(RELEASE, head_repository={"full_name": "fork"})]}],
                       [{"workflow_runs": [RELEASE]}, {"jobs": []}], self.proposal("altered")]:
            self.api.side_effect = values
            with self.assertRaises(SystemExit):
                promotion.main()

    def test_malformed_title_and_old_workflow_are_ineligible(self):
        title = RELEASE["display_title"]
        for invalid in [title + "\ninvalid", title + "; extra", title[:-1], title.split(" sha256:")[0]]:
            self.api.side_effect = [{"workflow_runs": [dict(RELEASE, display_title=invalid)]}]
            self.assertIsNone(promotion.verified_release(""))

    def test_failed_checks_or_changed_base_leave_the_pr_open(self):
        run = dict(head_branch="branch", head_sha="expected",
                   head_repository={"full_name": promotion.PLATFORM}, status="completed")
        for result in ["failure", "success"]:
            self.api.side_effect = [{"workflow_runs": [dict(run, conclusion=result)]}, {"object": {"sha": "later"}}]
            with self.assertRaises(SystemExit):
                promotion.merge_dev("branch", 12, "expected")

    def test_credentials_stay_in_the_platform(self):
        with patch.object(promotion, "HTTPSConnection") as client, \
             patch.dict(os.environ, BOT_TOKEN="app", VALIDATION_TOKEN="validation"):
            connection = client.return_value
            connection.getresponse.return_value.status = 200
            connection.getresponse.return_value.read.return_value = b"{}"
            for path, token in [(promotion.SOURCE + "/runs", None), (promotion.DEST + "/pulls", "Bearer app"),
                                (promotion.DEST + "/actions/runs", "Bearer validation")]:
                self.original_api(path)
                self.assertEqual(connection.request.call_args.args[3].get("Authorization"), token)

    def test_validation_for_another_commit_cannot_authorize_a_merge(self):
        self.api.return_value = {"workflow_runs": [{"head_branch": "branch", "head_sha": "other"}]}
        with self.assertRaisesRegex(SystemExit, "Timed out"):
            promotion.merge_dev("branch", 12, "expected")


class PromotionConfiguration(unittest.TestCase):
    def test_opt_in_and_repository_contract(self):
        workflow = Path(".github/workflows/promote-image.yml")
        config = yaml.load(workflow.read_text(), Loader=yaml.BaseLoader)
        self.assertEqual(set(config["on"]), {"schedule", "workflow_dispatch"})
        job = config["jobs"]["propose"]
        self.assertEqual(job["environment"], "image-promotion")
        for gate in (promotion.PLATFORM, "refs/heads/main", "github.ref_protected", "vars.IMAGE_PROMOTION",
                     "vars.PRODUCTION_PROMOTION"):
            self.assertIn(gate, job["if"])

    @unittest.skipUnless(Path("applications/url-shortener").is_dir(), "Optional shortener example excluded")
    def test_example_pins(self):
        self.assertEqual(promotion.IMAGES, Path("applications/url-shortener"))
        for env in ["dev", "prod"]:
            text = (promotion.IMAGES / env / "image.yaml").read_text()
            self.assertRegex(text, rf"^image: ghcr\.io/warrioricon/go-url-shortener@{promotion.DIGEST}\n\Z")
