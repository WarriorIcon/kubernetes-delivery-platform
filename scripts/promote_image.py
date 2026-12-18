"""Propose one verified image via GitHub. Only the opt-in dev path can merge."""

from base64 import b64encode
from http.client import HTTPSConnection
import json
import os
from pathlib import Path
import re
import time

APP = "WarriorIcon/go-url-shortener"
PLATFORM = "WarriorIcon/kubernetes-delivery-platform"
SOURCE = f"/repos/{APP}/actions"
DEST = f"/repos/{PLATFORM}"
IMAGES = Path("deploy/applications/url-shortener")
IMAGE = "ghcr.io/warrioricon/go-url-shortener"
DIGEST = r"sha256:[0-9a-f]{64}"


def api(path, method="GET", **data):
    # Read public app evidence anonymously. Never forward credentials on a redirect.
    headers = {"User-Agent": "kdp-promotion", "Content-Type": "application/json"}
    if path.startswith(DEST + "/"):
        token = "VALIDATION_TOKEN" if path.startswith(DEST + "/actions/") else "BOT_TOKEN"
        headers["Authorization"] = "Bearer " + os.environ[token]
    github = HTTPSConnection("api.github.com", timeout=20)
    try:
        github.request(method, path, json.dumps(data) if data else None, headers)
        response = github.getresponse()
        if not 200 <= response.status < 300:
            raise SystemExit(f"{method} {path} failed with HTTP {response.status}.")
        return json.load(response)
    finally:
        github.close()


def verified_release(requested):
    runs = api(f"{SOURCE}/workflows/release.yml/runs?branch=main&event=workflow_dispatch&status=success&per_page=100")
    for run in runs["workflow_runs"]:
        match = re.fullmatch(f"Shortener image · verify-public · main ({DIGEST})", run["display_title"])
        if not match or (requested and match[1] != requested):
            continue
        if (run["head_repository"]["full_name"] != APP or run["head_branch"] != "main"
                or run["event"] != "workflow_dispatch" or run["path"] != ".github/workflows/release.yml"
                or run["conclusion"] != "success"):
            raise SystemExit("Unexpected release workflow, repository, branch or result.")
        jobs = api(f"{SOURCE}/runs/{run['id']}/attempts/{run['run_attempt']}/jobs")
        if not any(j["name"] == "verify-public" and j["conclusion"] == "success" for j in jobs["jobs"]):
            raise SystemExit("Anonymous image verification did not pass.")
        return match[1], run["id"]
    return None


def merge_dev(branch, number, commit):
    # A branch edited after validation cannot be merged with this expected SHA.
    for _ in range(32):
        time.sleep(15)
        runs = api(f"{DEST}/actions/workflows/validate.yml/runs?event=pull_request&head_sha={commit}")
        for run in runs["workflow_runs"]:
            if (run["head_branch"] == branch and run["head_sha"] == commit
                    and run["head_repository"]["full_name"] == PLATFORM):
                if run["conclusion"] != "success":
                    if run["status"] == "completed":
                        raise SystemExit("Validation did not pass. Inspect the open PR.")
                    break
                if api(f"{DEST}/git/ref/heads/main")["object"]["sha"] != os.environ["GITHUB_SHA"]:
                    raise SystemExit("Main changed. Review the PR manually.")
                pr = api(f"{DEST}/pulls/{number}")
                if (pr["state"] != "open" or pr["draft"] or pr["changed_files"] != 1
                        or pr["base"]["ref"] != "main" or pr["base"]["repo"]["full_name"] != PLATFORM
                        or pr["base"]["sha"] != os.environ["GITHUB_SHA"]
                        or pr["head"]["ref"] != branch or pr["head"]["sha"] != commit
                        or pr["head"]["repo"]["full_name"] != PLATFORM):
                    raise SystemExit("The promotion PR changed. Review it manually.")
                result = api(f"{DEST}/pulls/{number}/merge", "PUT", sha=commit, merge_method="squash")
                if not result["merged"]:
                    raise SystemExit("Merge blocked. Inspect branch rules.")
                return
    raise SystemExit("Timed out waiting for validation. Review the open PR manually.")


def main():
    target, requested = os.environ["TARGET"], os.environ["DIGEST"]
    dev = IMAGES / "dev" / "image.yaml"
    if target == "production":
        if (not re.fullmatch(DIGEST, requested)
                or dev.read_text() != f"image: {IMAGE}@{requested}\n"):
            raise SystemExit("Production requires the exact digest currently selected in dev.")
        path = IMAGES / "prod" / "image.yaml"
    elif target == "dev" and not requested:
        path = dev
    else:
        raise SystemExit("Choose dev without a digest or production with a digest.")

    release = verified_release(requested)
    if not release:
        if requested:
            raise SystemExit("No matching public verification. Run verify-public again.")
        print("No eligible verification run found.")
        return
    digest, run_id = release
    line = f"image: {IMAGE}@{digest}\n"
    if path.read_text() == line:
        print("Already selected.")
        return
    branch = f"promotion/{target}-{digest[7:]}"
    # A closed or reverted PR is a durable decision. Do not re-offer the same digest.
    if api(f"{DEST}/pulls?state=all&base=main&head=WarriorIcon:{branch}"):
        print(f"Existing PR for {branch}. Review its history.")
        return
    pending = api(f"{DEST}/pulls?state=open&base=main&per_page=100")
    if any((pr["head"]["repo"] or {}).get("full_name") == PLATFORM
           and pr["head"]["ref"].startswith(f"promotion/{target}-") for pr in pending):
        raise SystemExit("Review the pending promotion before proposing a newer version.")
    base = os.environ["GITHUB_SHA"]
    blob = api(f"{DEST}/contents/{path}?ref={base}")["sha"]
    title = f"Promote URL shortener {digest[7:19]} to {target}"
    api(f"{DEST}/git/refs", "POST", ref="refs/heads/" + branch, sha=base)
    change = api(f"{DEST}/contents/{path}", "PUT", branch=branch, message=title,
                 sha=blob, content=b64encode(line.encode()).decode())
    if [p["sha"] for p in change["commit"]["parents"]] != [base]:
        raise SystemExit("Promotion branch changed before the digest update.")
    body = f"Use `{IMAGE}@{digest}`. [Public verification](https://github.com/{APP}/actions/runs/{run_id})."
    pr = api(f"{DEST}/pulls", "POST", title=title, body=body, head=branch, base="main")
    print(pr["html_url"])
    if target == "dev" and os.getenv("AUTO_MERGE_DEV") == "enabled":
        merge_dev(branch, pr["number"], change["commit"]["sha"])


if __name__ == "__main__":
    main()
