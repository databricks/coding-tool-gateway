"""Fetch the active flaky-test quarantine list from the Lakebase Postgres quarantine table.

Runs once per CI run (the `quarantine-list` job): mints a one-hour Lakebase credential for
the CI Databricks identity (M2M OAuth preferred, else the static bearer the integration tests
use), runs one read-only psql query, and writes the JSON file the unit shards read. It always
exits 0: a missing credential, a fork PR, or any error yields an empty list so the quarantine
can never fail a build. See docs/flaky-test-quarantine.md.
"""

from __future__ import annotations

import argparse
import base64
import csv
import io
import json
import os
import subprocess
import sys
import urllib.error
import urllib.request
from urllib.parse import urlparse

QUERY = "SELECT test_id, reason FROM {table} WHERE repo = :'repo' AND active"
TIMEOUT_SECONDS = 15


def workspace_base(host: str) -> str:
    parsed = urlparse(host if "://" in host else f"https://{host}")
    return f"https://{parsed.netloc}"


def _post_json(base: str, path: str, token: str, payload: dict) -> dict:
    request = urllib.request.Request(
        f"{base}{path}",
        data=json.dumps(payload).encode(),
        headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json"},
        method="POST",
    )
    with urllib.request.urlopen(request, timeout=TIMEOUT_SECONDS) as response:  # noqa: S310
        return json.load(response)


def mint_workspace_token(env: dict[str, str]) -> str:
    """An access token for the workspace that owns the Lakebase project: M2M OAuth when the
    service principal secrets are set (fresher than the static bearer), else the bearer."""
    client_id = env.get("DATABRICKS_CLIENT_ID", "").strip()
    secret = env.get("DATABRICKS_CLIENT_SECRET", "").strip()
    bearer = env.get("DATABRICKS_BEARER", "").strip()
    if not client_id or not secret:
        if bearer:
            return bearer
        raise ValueError("no Databricks credentials in this run (fork PR or unset secrets)")
    base = workspace_base(env["LAKEBASE_WORKSPACE_HOST"])
    request = urllib.request.Request(
        f"{base}/oidc/v1/token",
        data=b"grant_type=client_credentials&scope=all-apis",
        headers={
            "Authorization": "Basic " + base64.b64encode(f"{client_id}:{secret}".encode()).decode(),
            "Content-Type": "application/x-www-form-urlencoded",
        },
        method="POST",
    )
    with urllib.request.urlopen(request, timeout=TIMEOUT_SECONDS) as response:  # noqa: S310
        return json.load(response)["access_token"]


def identity_name(base: str, token: str) -> str:
    """The CI identity's SCIM userName: a user's email or a service principal's application ID.
    Doubles as the Lakebase Postgres username, and printed once so the first CI run shows
    exactly which role needs the read grant (docs/flaky-test-quarantine.md)."""
    request = urllib.request.Request(
        f"{base}/api/2.0/preview/scim/v2/Me",
        headers={"Authorization": f"Bearer {token}"},
    )
    with urllib.request.urlopen(request, timeout=TIMEOUT_SECONDS) as response:  # noqa: S310
        return json.load(response)["userName"]


def mint_pg_password(base: str, token: str, endpoint: str) -> str:
    """A one-hour Lakebase OAuth token used as the psql password."""
    return _post_json(base, "/api/2.0/postgres/credentials", token, {"endpoint": endpoint})["token"]


def parse_rows(csv_text: str) -> list[dict[str, str]]:
    """Return [{test_id, reason}] from psql --csv output (one header row)."""
    rows = list(csv.reader(io.StringIO(csv_text)))
    if rows and rows[0] == ["test_id", "reason"]:
        rows = rows[1:]
    return [
        {"test_id": row[0], "reason": row[1] or "no reason recorded"}
        for row in rows
        if row and row[0]
    ]


def run_query(env: dict[str, str], user: str, password: str) -> list[dict[str, str]]:
    """One read-only psql query; the repo is a psql variable, never interpolated into the SQL.
    The query goes over stdin because psql only expands :'var' in stdin/-f input, not in -c."""
    command = [
        "psql",
        "--csv",
        "--host",
        env["LAKEBASE_PG_HOST"],
        "--port",
        env.get("LAKEBASE_PG_PORT", "5432"),
        "--dbname",
        env["LAKEBASE_PG_DATABASE"],
        "--username",
        user,
        "--set",
        f"repo={env['QUARANTINE_REPO']}",
    ]
    # Runs in the ubuntu-only quarantine-list job with stdlib only, before UG is installed.
    result = subprocess.run(  # noqa: TID251
        command,
        input=QUERY.format(table=env["QUARANTINE_TABLE"]),
        capture_output=True,
        text=True,
        timeout=TIMEOUT_SECONDS,
        env={**os.environ, "PGPASSWORD": password},
        check=False,
    )
    if result.returncode != 0:
        raise ValueError(f"psql exited {result.returncode}: {result.stderr.strip()}")
    return parse_rows(result.stdout)


def fetch(env: dict[str, str]) -> list[dict[str, str]]:
    base = workspace_base(env["LAKEBASE_WORKSPACE_HOST"])
    token = mint_workspace_token(env)
    user = env.get("LAKEBASE_PG_USER", "").strip() or identity_name(base, token)
    print(f"quarantine: CI identity {user} on {env['LAKEBASE_WORKSPACE_HOST']}")
    password = mint_pg_password(base, token, env["LAKEBASE_ENDPOINT"])
    return run_query(env, user, password)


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
        except (
            OSError,
            ValueError,
            KeyError,
            subprocess.SubprocessError,
            urllib.error.URLError,
        ) as error:
            # Fail open: an unreachable table must not block CI.
            print(
                f"quarantine: fetch failed, continuing with none: {type(error).__name__}: {error}"
            )
    with open(args.output, "w", encoding="utf-8") as output:
        json.dump({"tests": tests}, output)
    return 0


if __name__ == "__main__":
    sys.exit(main())
