"""Verify the active gcloud user and Terraform's Application Default Credentials."""

from hashlib import sha256
import http.client
import json
import os
from pathlib import Path
import re
import subprocess


def private_dir(checkout=None):
    """Isolate credentials by checkout, including worktrees and fresh clones at a reused path."""
    root = Path(__file__).resolve().parents[1] if checkout is None else Path(checkout).resolve()
    git = root / ".git"
    key = f"{root}:{git.stat().st_ino}" if git.exists() else str(root)
    fingerprint = sha256(os.fsencode(key)).hexdigest()[:24]
    path = Path.home() / ".local/share/kdp/checkouts" / fingerprint
    if path.resolve() != path or root == path or root in path.parents:
        raise SystemExit("Use a private, unlinked profile outside the checkout.")
    return path


def _gcloud(*args):
    # Keep credentials and diagnostics out of the terminal and gcloud log files.
    return subprocess.check_output(
        ["gcloud", "auth", *args, "--quiet", "--verbosity=error"],
        env={**os.environ, "CLOUDSDK_CORE_LOG_HTTP": "false", "CLOUDSDK_CORE_DISABLE_FILE_LOGGING": "true"},
        text=True, timeout=30, stdin=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
    ).strip()


def _subject(token, expected):
    if not re.fullmatch(r"[A-Za-z0-9._~+/-]+=*", token):
        raise ValueError

    # Use Google's fixed OpenID Connect UserInfo endpoint. Never follow redirects.
    connection = http.client.HTTPSConnection("openidconnect.googleapis.com", timeout=10)
    try:
        connection.request("GET", "/v1/userinfo", headers={"Authorization": "Bearer " + token})
        response = connection.getresponse()
        if response.status != 200:
            raise ValueError
        claims = json.loads(response.read(16384))
    finally:
        connection.close()

    if not isinstance(claims, dict) or claims.get("email_verified") is not True:
        raise ValueError
    email, subject = claims.get("email"), claims.get("sub")
    if not isinstance(email, str) or email.casefold() != expected.casefold():
        raise ValueError
    if not isinstance(subject, str) or not subject.strip():
        raise ValueError
    return subject


def verify_identity():
    """Return the single active user only when both credentials identify that user."""
    try:
        account = _gcloud("list", "--filter=status:ACTIVE", "--format=value(account)")
        if not re.fullmatch(r"[^@\s]+@[^@\s]+", account) or account.casefold().endswith(".gserviceaccount.com"):
            raise ValueError

        # An active account label alone cannot detect an effective identity override.
        cli = _subject(_gcloud("print-access-token"), account)
        adc = _subject(_gcloud(
            "application-default", "print-access-token",
            "--scopes=openid,https://www.googleapis.com/auth/userinfo.email",
        ), account)
        if cli != adc:
            raise ValueError
        return account
    except (OSError, subprocess.SubprocessError, http.client.HTTPException, ValueError, RecursionError):
        raise SystemExit("Could not verify the same Google user for gcloud and ADC. Check the private login.") from None
