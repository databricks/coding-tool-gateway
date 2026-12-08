"""CUJ: a client connects to Codex's real app-server through ug."""

import json
import re

import pytest

pytestmark = [pytest.mark.live, pytest.mark.codex]


@pytest.mark.parametrize("separator", [False, True], ids=["direct", "launcher-separator"])
@pytest.mark.parametrize(
    "routing",
    ["0", pytest.param("1", marks=pytest.mark.codex_smart_routing)],
    ids=["routing-off", "routing-on"],
)
def test_ug_codex_app_server_client_initializes(live_session, workspace, separator, routing):
    """Scenario: configure Codex and connect a real stdio client to ug codex app-server.

    Expected: initialize returns a valid JSON-RPC result, diagnostics stay off
    the protocol stream, and no routing wrapper starts. The app-server lists ug's
    subagent routing hook with routing on and not with routing off.
    """
    session = live_session
    session.run(
        "configure",
        "--agents",
        "codex",
        "--workspace",
        workspace,
        "--skip-validate",
        "--skip-upgrade",
        "--disable-databricks-ai-tools",
    )
    session.env["ENABLE_SMART_ROUTING_V2"] = routing

    args = ["app-server", "--listen", "stdio://"]
    if separator:
        args.insert(0, "--")
    listed = session.app_server_handshake(
        args, request=("hooks/list", {"cwds": [str(session.cwd)]})
    )
    commands = [
        hook.get("command") or "" for entry in listed["result"]["data"] for hook in entry["hooks"]
    ]
    routes_subagents = any("codex-router-hook route-subagent" in command for command in commands)
    assert routes_subagents is (routing == "1"), commands
    session.assert_not_routed()


def test_ug_codex_app_server_runs_unrouted_below_routing_floor(live_session, workspace):
    """Scenario: connect a real stdio client through the supported-version gate.

    Expected: supported clients initialize. An old Codex is rejected without prompting or
    consuming the JSON-RPC input as an upgrade answer.
    """
    session = live_session
    version = re.search(
        r"(\d+)\.(\d+)\.(\d+)", session.run("--version", binary=session.which("codex")).stdout
    )
    assert version, "`codex --version` reported no semver"
    if tuple(map(int, version.groups())) < (0, 171, 0):
        result = session.run(
            "codex",
            "app-server",
            "--listen",
            "stdio://",
            input_text='{"jsonrpc":"2.0","id":1,"method":"initialize","params":{}}\n',
            ok=False,
        )
        assert result.returncode != 0
        assert not result.stdout.strip()
        assert "ug requires Codex 0.171.0 or newer" in " ".join(result.stderr.split())
        assert "Upgrade Codex if available?" not in result.stderr
        return
    session.run(
        "configure",
        "--agents",
        "codex",
        "--workspace",
        workspace,
        "--skip-validate",
        "--skip-upgrade",
        "--disable-databricks-ai-tools",
    )
    session.env["ENABLE_SMART_ROUTING_V2"] = "1"

    response = session.app_server_handshake(["app-server", "--listen", "stdio://"])

    assert response["result"]["userAgent"]
    recorded = json.loads((session.artifacts / "app-server.json").read_text())
    diagnostics = " ".join("".join(recorded["stderr"]).split())
    assert "Upgrade Codex if available?" not in diagnostics, diagnostics
    session.assert_not_routed()
