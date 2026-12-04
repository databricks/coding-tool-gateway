"""Start the plain-HTTP loopback Mock LLM server detached for a CI job."""

from __future__ import annotations

import argparse
import json
import os
import platform
import subprocess
import sys
import time
import urllib.request
from pathlib import Path


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Launch loopback Mock LLM server detached")
    parser.add_argument("--upstream", default="")
    parser.add_argument("--mode", choices=("mock", "passthrough"), default="mock")
    parser.add_argument("--state-dir", type=Path, required=True)
    parser.add_argument("--port", type=int, default=0)
    args = parser.parse_args(argv)

    upstream = (
        args.upstream.strip()
        or os.environ.get("UCODE_TEST_WORKSPACE", "").strip()
        or os.environ.get("E2E_ADMIN_WORKSPACE", "").strip()
        or os.environ.get("DATABRICKS_HOST", "").strip()
    ).rstrip("/")

    repo_root = Path(__file__).resolve().parents[2]
    state_dir = args.state_dir.resolve()
    state_dir.mkdir(parents=True, exist_ok=True)
    ready_path = state_dir / "ready.json"
    if ready_path.exists():
        ready_path.unlink()
    log_path = state_dir / "mock-llm.log"

    cmd = [
        sys.executable,
        "-m",
        "scripts.mock_llm.server",
        "--port",
        str(args.port),
        "--upstream",
        upstream,
        "--mode",
        args.mode,
        "--state-dir",
        str(state_dir),
    ]
    env = dict(os.environ)
    env["PYTHONPATH"] = str(repo_root) + (
        os.pathsep + env["PYTHONPATH"] if env.get("PYTHONPATH") else ""
    )

    kwargs: dict[str, object] = {
        "cwd": str(repo_root),
        "env": env,
        "stdin": subprocess.DEVNULL,
        "stderr": subprocess.STDOUT,
    }
    if platform.system() == "Windows":
        kwargs["creationflags"] = (
            getattr(subprocess, "DETACHED_PROCESS", 0)
            | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
            | getattr(subprocess, "CREATE_NO_WINDOW", 0)
        )
    else:
        kwargs["start_new_session"] = True

    with log_path.open("wb") as log_file:
        kwargs["stdout"] = log_file
        subprocess.Popen(cmd, **kwargs)  # noqa: TID251  # type: ignore[arg-type]

    deadline = time.monotonic() + 15.0
    while time.monotonic() < deadline:
        if ready_path.is_file():
            break
        time.sleep(0.1)
    else:
        tail = log_path.read_text(encoding="utf-8", errors="replace")[-2000:]
        raise RuntimeError(f"Mock LLM server did not become ready within 15s:\n{tail}")

    ready = json.loads(ready_path.read_text(encoding="utf-8"))
    url = str(ready["url"])
    with urllib.request.urlopen(f"{url}/__ug_mock_llm_health", timeout=10) as resp:
        assert resp.status == 200, f"Unexpected health status {resp.status}"
        health = json.loads(resp.read().decode("utf-8"))
    print(f"[mock-llm] ready: {health}", flush=True)

    gh_env = os.environ.get("GITHUB_ENV")
    if gh_env:
        with Path(gh_env).open("a", encoding="utf-8") as fh:
            fh.write(f"UG_MOCK_LLM_URL={url}\n")
            fh.write(f"UG_MOCK_LLM_MODE={args.mode}\n")
            fh.write(f"UG_MOCK_LLM_STATE_DIR={state_dir}\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
