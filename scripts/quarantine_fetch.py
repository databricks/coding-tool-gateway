"""Fetch the active flaky-test quarantine list from the Databricks quarantine table.

Runs once per CI run (the `quarantine-list` job), writes a JSON file the unit shards read, and
always exits 0: a missing credential, a fork PR, or any API error yields an empty list so the
quarantine can never fail a build. See docs/flaky-test-quarantine.md.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import urllib.error
import urllib.request
from urllib.parse import urlparse

QUERY = "SELECT test_id, reason FROM {table} WHERE repo = :repo AND active = true"
TIMEOUT_SECONDS = 15


def workspace_base(host: str) -> str:
    parsed = urlparse(host if "://" in host else f"https://{host}")
    return f"https://{parsed.netloc}"


def build_request(host: str, token: str, warehouse_id: str, table: str, repo: str):
    payload = {
        "warehouse_id": warehouse_id,
        "statement": QUERY.format(table=table),
        "parameters": [{"name": "repo", "value": repo, "type": "STRING"}],
        "wait_timeout": "10s",
        "on_wait_timeout": "CANCEL",
        "disposition": "INLINE",
        "format": "JSON_ARRAY",
    }
    return urllib.request.Request(
        f"{workspace_base(host)}/api/2.0/sql/statements",
        data=json.dumps(payload).encode(),
        headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json"},
        method="POST",
    )


def parse_response(body: dict) -> list[dict[str, str]]:
    """Return [{test_id, reason}] from a Statement API response; raise ValueError otherwise."""
    state = (body.get("status") or {}).get("state")
    if state != "SUCCEEDED":
        error = (body.get("status") or {}).get("error") or {}
        raise ValueError(f"statement state {state}: {error.get('message', '')}")
    rows = (body.get("result") or {}).get("data_array") or []
    return [
        {"test_id": row[0], "reason": row[1] or "no reason recorded"}
        for row in rows
        if row and row[0]
    ]


def fetch(env: dict[str, str]) -> list[dict[str, str]]:
    host = env.get("QUARANTINE_HOST", "").strip()
    token = env.get("QUARANTINE_TOKEN", "").strip()
    if not host or not token:
        raise ValueError("no quarantine credentials in this run (fork PR or unset secrets)")
    request = build_request(
        host,
        token,
        env["QUARANTINE_WAREHOUSE_ID"],
        env["QUARANTINE_TABLE"],
        env["QUARANTINE_REPO"],
    )
    with urllib.request.urlopen(request, timeout=TIMEOUT_SECONDS) as response:  # noqa: S310
        return parse_response(json.load(response))


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output")
    parser.add_argument("--disabled", action="store_true", help="write an empty list")
    args = parser.parse_args(argv)
    tests: list[dict[str, str]] = []
    if args.disabled:
        print("quarantine: disabled for this event; writing an empty list")
    else:
        try:
            tests = fetch(dict(os.environ))
            print(f"quarantine: {len(tests)} active quarantined test(s)")
        except (OSError, ValueError, KeyError, urllib.error.URLError) as error:
            # Fail open: an unreachable table must not block CI.
            print(
                f"quarantine: fetch failed, continuing with none: {type(error).__name__}: {error}"
            )
    with open(args.output, "w", encoding="utf-8") as output:
        json.dump({"tests": tests}, output)
    return 0


if __name__ == "__main__":
    sys.exit(main())
