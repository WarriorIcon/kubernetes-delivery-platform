"""Check one PostgreSQL-backed link through a rollout without following redirects."""

import argparse
from collections import Counter
from http.client import HTTPConnection, HTTPException
import json
from math import ceil
import re
import sys
import time


SERVICE = "url-shortener.lab-dev.svc.cluster.local"
ORIGINAL = "https://example.com/rollout?link=original"
FEATURE = "https://example.org/rollout?link=candidate"
PATH = re.compile(r"/r/[A-Za-z0-9_-]{12}")
INTERVAL = 0.2


class Failure(Exception):
    """Safe diagnostic that never includes a response body or a returned URL."""


def request(path, destination=None):
    # Use a new TCP connection for each sample so a keep-alive cannot mask a rollout.
    connection = HTTPConnection(SERVICE, 8080, timeout=3)
    try:
        if destination is None:
            connection.request("GET", path)
        else:
            connection.request("POST", path, json.dumps({"url": destination}),
                               {"Content-Type": "application/json"})
        response = connection.getresponse()
        return response.status, response.headers, response.read(8192)
    except TimeoutError:
        raise Failure("timeout") from None
    except (OSError, HTTPException):
        raise Failure("connection_error") from None
    finally:
        connection.close()


def verify(path, destination=ORIGINAL):
    status, headers, _ = request(path)
    if status != 307:
        raise Failure(f"redirect_http_{status}")
    if headers.get_all("Location") != [destination]:
        raise Failure("incorrect_location")
    if headers.get_all("X-Lookup-Source") != ["postgres"]:
        raise Failure("incorrect_source")


def create(destination, expected):
    status, _, body = request("/links", destination)
    if status != expected:
        raise Failure(f"expected_{expected}_received_{status}")
    if status == 422:
        return None
    try:
        link = json.loads(body)
        path = link["redirect_path"]
        if not PATH.fullmatch(path) or link["url"] != destination or path != "/r/" + link["code"]:
            raise Failure("invalid_link")
    except (ValueError, TypeError, KeyError):
        raise Failure("invalid_link") from None
    verify(path, destination)
    return path


def check(path, release):
    verify(path)
    # Release B adds one synthetic origin. The original link must survive both policies.
    expected = 201 if release == "b" else 422
    create(FEATURE, expected)
    print(json.dumps({"release": release, "original": 307, "source": "postgres", "feature": expected}))


def watch(path, seconds):
    failures = Counter()
    durations = []
    start = time.monotonic()
    next_report = start + 10

    def report(now, final):
        elapsed = now - start
        total = len(durations)
        print(json.dumps({
            "final": final,
            "seconds": round(elapsed, 2),
            "requests": total,
            "requests_per_second": round(total / max(elapsed, 0.001), 2),
            "p95_ms": round(sorted(durations)[ceil(total * 0.95) - 1], 2),
            "failures": sum(failures.values()),
            "reasons": failures,
        }), flush=True)

    while time.monotonic() - start < seconds:
        before = time.monotonic()
        try:
            verify(path)
        except Failure as exc:
            failures[str(exc)] += 1
        after = time.monotonic()
        durations.append((after - before) * 1000)
        if after >= next_report:
            report(after, False)
            next_report = after + 10
        time.sleep(max(0, min(before + INTERVAL, start + seconds) - time.monotonic()))
    report(time.monotonic(), True)
    return int(bool(failures))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("seed", help="Create an original link and print only its verified path.")
    single = commands.add_parser("check", help="Check the original and expected allowlist.")
    single.add_argument("path")
    single.add_argument("release", choices=("a", "b"))
    stream = commands.add_parser("watch", help="Sample the same link up to five times per second.")
    stream.add_argument("path")
    stream.add_argument("--seconds", type=int, default=900)
    args = parser.parse_args()
    if args.command != "seed" and not PATH.fullmatch(args.path):
        parser.error("Provide the original /r/ path returned by seed.")
    if args.command == "watch" and not 1 <= args.seconds <= 3600:
        parser.error("Choose a duration between 1 and 3600 seconds.")

    try:
        if args.command == "seed":
            print(create(ORIGINAL, 201))
        elif args.command == "check":
            check(args.path, args.release)
        else:
            return watch(args.path, args.seconds)
    except Failure as exc:
        print(str(exc), file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
