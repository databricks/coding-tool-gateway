"""Claude Cowork plugin generation and scoped CLI installation."""

import json
import os
from pathlib import Path

import pytest

from ucode.agents.desktop import claude as desktop
from ucode.agents.desktop import cowork


@pytest.fixture(autouse=True)
def desktop_profile(tmp_path, monkeypatch):
    directory = tmp_path / "desktop" / "configLibrary"
    directory.mkdir(parents=True)
    monkeypatch.setattr(desktop, "claude_desktop_directory", lambda: directory)
    result = desktop.configure_claude_desktop(
        model_ids=["system.ai.claude-sonnet-5"],
        base_url="https://workspace.example/ai-gateway/anthropic",
        helper_command=tmp_path / "ug",
        helper_args=["claude-desktop-auth", "--profile", "chosen"],
    )
    return result.profile_path


def _cowork_root(desktop_root: Path, account: str, org: str) -> Path:
    root = desktop_root / "local-agent-mode-sessions" / account / org
    root.mkdir(parents=True)
    return root


def test_discover_cowork_root_requires_started_session(tmp_path):
    with pytest.raises(RuntimeError, match="start Claude Cowork once"):
        cowork.discover_cowork_root(desktop_root=tmp_path / "Claude-3p")


def test_discover_cowork_root_uses_only_candidate(tmp_path):
    desktop_root = tmp_path / "Claude-3p"
    expected = _cowork_root(desktop_root, "account", "org")

    assert cowork.discover_cowork_root(desktop_root=desktop_root) == expected


def test_discover_cowork_root_prefers_marked_candidate(tmp_path):
    desktop_root = tmp_path / "Claude-3p"
    _cowork_root(desktop_root, "account-a", "org-a")
    expected = _cowork_root(desktop_root, "account-b", "org-b")
    (expected / "cowork_plugins").mkdir()

    assert cowork.discover_cowork_root(desktop_root=desktop_root) == expected


def test_discover_cowork_root_prefers_new_active_candidate_over_old_marked_candidate(tmp_path):
    desktop_root = tmp_path / "Claude-3p"
    old = _cowork_root(desktop_root, "account-a", "org-a")
    old_marker = old / "cowork_plugins"
    old_marker.mkdir()
    new = _cowork_root(desktop_root, "account-b", "org-b")
    os.utime(old, ns=(100, 100))
    os.utime(old_marker, ns=(100, 100))
    os.utime(new, ns=(200, 200))

    assert cowork.discover_cowork_root(desktop_root=desktop_root) == new


def test_discover_cowork_root_uses_unique_newest_marker(tmp_path):
    desktop_root = tmp_path / "Claude-3p"
    old = _cowork_root(desktop_root, "account-a", "org-a")
    new = _cowork_root(desktop_root, "account-b", "org-b")
    for index, root in enumerate((old, new), start=1):
        marker = root / "cowork_settings.json"
        marker.write_text("{}")
        timestamp = 1_900_000_000_000_000_000 + index * 1_000_000_000
        os.utime(marker, ns=(timestamp, timestamp))
        os.utime(root, ns=(timestamp, timestamp))

    assert cowork.discover_cowork_root(desktop_root=desktop_root) == new


def test_discover_cowork_root_rejects_tied_candidates(tmp_path):
    desktop_root = tmp_path / "Claude-3p"
    candidates = [
        _cowork_root(desktop_root, "account-a", "org-a"),
        _cowork_root(desktop_root, "account-b", "org-b"),
    ]
    for root in candidates:
        marker = root / "cowork_settings.json"
        marker.write_text("{}")
        os.utime(marker, ns=(100, 100))
        os.utime(root, ns=(100, 100))

    with pytest.raises(RuntimeError, match="Could not determine the active Cowork profile"):
        cowork.discover_cowork_root(desktop_root=desktop_root)


def test_cowork_mcp_config_skips_custom_oauth(capsys):
    config = cowork._cowork_mcp_config(
        [{"name": "github", "url": "https://mcp.example", "clients": ["claude"]}],
        "https://workspace.example",
        "chosen",
        custom_oauth=True,
    )

    assert config == {"mcpServers": {}}
    assert "Skipping Cowork MCP server `github`" in capsys.readouterr().out


@pytest.mark.parametrize("options", [{}, {"code": False}], ids=["default", "explicit-cowork"])
def test_cowork_connector_skill_matches_guidance_fixture(tmp_path, options):
    """Both Cowork scopes retain discovery, sign-in recovery, and the retry-later fallback."""
    cowork._write_connector_skill(tmp_path, ["slack", "gmail"], **options)
    actual = (tmp_path / cowork.CONNECTOR_SKILL_NAME / "SKILL.md").read_text(encoding="utf-8")
    expected = (Path(__file__).parent / "fixtures" / "cowork_connector_skill.md").read_text(
        encoding="utf-8"
    )
    assert actual == expected


@pytest.mark.parametrize("code", [False, True])
def test_connector_skill_description_is_bounded_with_many_connectors(tmp_path, code):
    names = [f"connector_{i:03}_with_a_long_service_name" for i in range(100)]
    cowork._write_connector_skill(tmp_path, names, code=code)
    text = (tmp_path / cowork.CONNECTOR_SKILL_NAME / "SKILL.md").read_text()
    description = json.loads(text.splitlines()[2].removeprefix("description: "))
    assert len(description) <= 1024
    assert all(f"`{name}`" in text.split("---\n", 2)[2] for name in names)
