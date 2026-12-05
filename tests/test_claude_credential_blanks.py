import json
from types import SimpleNamespace

import pytest

from tests.test_claude_header_mod import _managed_env
from ucode.agents import claude

WS = "https://example.cloud.databricks.com"
BLANKS = {"ANTHROPIC_AUTH_TOKEN": "", "ANTHROPIC_API_KEY": ""}
PROVIDER_BLANKS = {"CLAUDE_CODE_USE_BEDROCK": "", "CLAUDE_CODE_USE_VERTEX": ""}
ALL_BLANKS = {**BLANKS, **PROVIDER_BLANKS}
MODEL = "databricks-claude-sonnet-4"


@pytest.fixture
def env(tmp_path, monkeypatch):
    """The header-mod tests' real reconcile flow, run as `ug configure`; tests call `request_explicit_configure(False)` for a launch."""
    managed_path, _root, writes = _managed_env(tmp_path, monkeypatch)
    claude.request_explicit_configure()
    yield SimpleNamespace(
        managed=managed_path, user=tmp_path / "ucode-settings.json", writes=writes, mp=monkeypatch
    )
    claude.request_explicit_configure(False)


def _env(path):
    return json.loads(path.read_text())["env"]


STATE = {"workspace": WS, "codex_models": []}


def test_overlay_blanks_both_for_helper_and_relayed_launches():
    for relayed in (False, True):
        overlay, keys = claude.render_overlay(
            WS,
            MODEL,
            {},
            relayed=relayed,
            relayed_base_url="http://127.0.0.1:9" if relayed else None,
        )
        assert {k: overlay["env"][k] for k in ALL_BLANKS} == ALL_BLANKS
        assert all(["env", k] in keys for k in ALL_BLANKS)


def test_conflicts_ignore_the_blanks():
    existing = {"env": {"ANTHROPIC_API_KEY": "x", "ANTHROPIC_BASE_URL": "a"}}
    desired = {"env": {"ANTHROPIC_BASE_URL": "b"}}
    paths = [*claude.CLAUDE_BLANKED_ENV_PATHS, ["env", "ANTHROPIC_BASE_URL"]]
    assert claude._managed_settings_conflicts(existing, desired, paths) == [
        "env.ANTHROPIC_BASE_URL"
    ]
