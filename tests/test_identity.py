"""Exercise the private Google identity check without cloud credentials or network access."""

from contextlib import redirect_stderr, redirect_stdout
import io
import json
import subprocess
import unittest
from unittest.mock import patch

from scripts import identity


ACCOUNT = "operator@example.invalid"
CLAIMS = {"sub": "user-one", "email": ACCOUNT, "email_verified": True}


class IdentityTests(unittest.TestCase):
    def setUp(self):
        command = patch("scripts.identity.subprocess.check_output")
        network = patch("scripts.identity.http.client.HTTPSConnection")
        self.command = command.start()
        self.addCleanup(command.stop)
        self.network = network.start()
        self.addCleanup(network.stop)
        self.command.side_effect = [ACCOUNT, "cli-marker", "adc-marker"]
        self.connection = self.network.return_value
        self.response = self.connection.getresponse.return_value
        self.response.status = 200
        self.response.read.return_value = json.dumps(CLAIMS).encode()

    def assert_stops_privately(self):
        output = io.StringIO()
        with redirect_stdout(output), redirect_stderr(output), self.assertRaises(SystemExit) as error:
            identity.verify_identity()
        self.assertEqual(output.getvalue(), "")
        for private in (ACCOUNT, "cli-marker", "adc-marker", "secret-error"):
            self.assertNotIn(private, str(error.exception))

    def test_verified_cli_and_adc_use_distinct_in_memory_tokens(self):
        output = io.StringIO()
        with redirect_stdout(output), redirect_stderr(output):
            self.assertEqual(identity.verify_identity(), ACCOUNT)
        self.assertEqual(output.getvalue(), "")
        calls = self.command.call_args_list
        self.assertIn("--filter=status:ACTIVE", calls[0].args[0])
        self.assertEqual(calls[1].args[0][:3], ["gcloud", "auth", "print-access-token"])
        self.assertEqual(calls[2].args[0][2:4], ["application-default", "print-access-token"])
        for call in calls:
            self.assertNotIn("cli-marker", str(call.args))
            self.assertNotIn("adc-marker", str(call.args))
            self.assertEqual(call.kwargs["stderr"], subprocess.DEVNULL)
            self.assertEqual(call.kwargs["env"]["CLOUDSDK_CORE_DISABLE_FILE_LOGGING"], "true")
            self.assertEqual(call.kwargs["env"]["CLOUDSDK_CORE_LOG_HTTP"], "false")
            self.assertGreater(call.kwargs["timeout"], 0)
        self.assertEqual(self.network.call_count, 2)
        self.assertEqual(self.connection.close.call_count, 2)
        for call in self.network.call_args_list:
            self.assertEqual(call.args, ("openidconnect.googleapis.com",))
            self.assertGreater(call.kwargs["timeout"], 0)
        for call, token in zip(self.connection.request.call_args_list, ("cli-marker", "adc-marker"), strict=True):
            self.assertEqual(call.args, ("GET", "/v1/userinfo"))
            self.assertEqual(call.kwargs["headers"], {"Authorization": "Bearer " + token})

    def test_missing_or_ambiguous_active_user(self):
        for account in ("", ACCOUNT + "\nother@example.invalid", "worker@example.iam.gserviceaccount.com"):
            with self.subTest(account=account):
                self.command.side_effect = [account]
                self.assert_stops_privately()
                self.network.assert_not_called()

    def test_cli_credential_differs_from_active_account(self):
        self.response.read.return_value = json.dumps({**CLAIMS, "email": "other@example.invalid"})
        self.assert_stops_privately()
        self.assertEqual(self.network.call_count, 1)

    def test_adc_claims_must_be_verified_and_match_cli(self):
        for claims in ({"email": "other@example.invalid"}, {"email_verified": "true"},
                       {"email_verified": False}, {"sub": "user-two"}, {"sub": ""}, {"email": None}):
            with self.subTest(claims=claims):
                self.command.side_effect = [ACCOUNT, "cli-marker", "adc-marker"]
                self.response.read.side_effect = [json.dumps(CLAIMS), json.dumps({**CLAIMS, **claims})]
                self.assert_stops_privately()

    def test_redirect_is_rejected_without_reading_body(self):
        self.response.status = 302
        self.assert_stops_privately()
        self.response.read.assert_not_called()
        self.connection.close.assert_called_once()

    def test_failures_never_echo_errors_or_tokens(self):
        self.command.side_effect = subprocess.CalledProcessError(1, ["secret-error"], output="cli-marker")
        self.assert_stops_privately()
        self.command.side_effect = [ACCOUNT, "cli-marker\nsecret-error"]
        self.assert_stops_privately()
        self.network.assert_not_called()
        self.command.side_effect = [ACCOUNT, "cli-marker"]
        self.response.read.return_value = b"secret-error"
        self.assert_stops_privately()
        self.command.side_effect = [ACCOUNT, "cli-marker"]
        self.connection.request.side_effect = TimeoutError("secret-error")
        self.assert_stops_privately()
        self.assertEqual(self.connection.close.call_count, 2)
