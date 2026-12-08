"""CUJ: a client connects to Codex's real app-server through ug."""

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


@pytest.mark.managed_fixture
@pytest.mark.codex_smart_routing
def test_ug_codex_app_server_refuses_below_version_floor(version_aware_codex_session):
    """Scenario: run ug codex app-server on a Codex older than ug's version floor, as the managed
    smart lane's isolated old install provides.

    Expected: ug exits with the requirement and upgrade guidance instead of prompting, so it
    reads nothing from the protocol stream and writes nothing to stdout. The suite has no skips,
    so a Codex that meets the floor returns early; the other app-server cases cover it.
    """
    session = version_aware_codex_session
    version = re.search(
        r"(\d+)\.(\d+)\.(\d+)", session.run("--version", binary=session.which("codex")).stdout
    )
    assert version, "`codex --version` reported no semver"
    if tuple(map(int, version.groups())) >= (0, 172, 0):
        return
    # An answer on stdin proves the prompt, if it were shown, would consume the client's stream.
    result = session.run(
        "codex", "app-server", "--listen", "stdio://", ok=False, input_text="y\n", timeout=60
    )

    diagnostics = " ".join(result.stderr.split())
    assert result.returncode != 0, diagnostics
    assert "ug requires Codex 0.172.0 or newer" in diagnostics, diagnostics
    assert "Upgrade Codex if available?" not in diagnostics, diagnostics
    assert result.stdout == ""
    session.assert_not_routed()
