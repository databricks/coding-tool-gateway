"""Temporarily restrict native search for a Cowork MCP test session."""

import argparse
import json
import os
from pathlib import Path
from urllib.parse import urlsplit


def apply(profile: Path, backup: Path) -> None:
    original = profile.read_bytes()
    settings = json.loads(original.decode("utf-8-sig"))
    disabled = settings.get("disabledBuiltinTools", [])
    if not isinstance(disabled, list) or any(not isinstance(item, str) for item in disabled):
        raise ValueError("Desktop disabledBuiltinTools must be a list of strings")
    settings["disabledBuiltinTools"] = list(dict.fromkeys([*disabled, "WebSearch"]))
    for server in settings.get("managedMcpServers", []):
        if "mcp-proxy" in server.get("args", []):
            server.setdefault("env", {})["UCODE_RELAYED_PROXY_DIAGNOSTICS"] = "1"
    with os.fdopen(os.open(backup, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "wb") as stream:
        stream.write(original)
    profile.write_text(json.dumps(settings), encoding="utf-8")


def restore(profile: Path, backup: Path) -> None:
    profile.write_bytes(backup.read_bytes())
    backup.unlink()


def observe(profile: Path, backup: Path, endpoint: str) -> None:
    if os.environ.get("GITHUB_ACTIONS") != "true":
        raise RuntimeError("Use a disposable GitHub runner")
    address = urlsplit(endpoint)
    if (
        address.scheme != "http"
        or address.hostname != "127.0.0.1"
        or not address.port
        or address.path
        or address.query
        or address.fragment
        or address.username is not None
        or address.password is not None
    ):
        raise ValueError("Telemetry collector must use a loopback HTTP endpoint")
    original = profile.read_bytes()
    settings = json.loads(original.decode("utf-8-sig"))
    settings.update(otlpEndpoint=endpoint, otlpProtocol="http/protobuf", otlpTracesEnabled=True)
    settings.pop("otlpHeadersHelper", None)
    with os.fdopen(os.open(backup, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "wb") as stream:
        stream.write(original)
    profile.write_text(json.dumps(settings), encoding="utf-8")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("apply", "restore", "observe"))
    parser.add_argument("profile", type=Path)
    parser.add_argument("backup", type=Path)
    parser.add_argument("--endpoint")
    args = parser.parse_args()
    if args.action == "observe":
        observe(args.profile, args.backup, args.endpoint or "")
    else:
        {"apply": apply, "restore": restore}[args.action](args.profile, args.backup)
