"""Offline checks for the managed Codex state-preservation assertions."""

from pathlib import Path
from types import SimpleNamespace

import pytest

from tests.integration.utils.managed import codex_state_and_agent_files


@pytest.mark.parametrize(
    "relative_path",
    [
        ".ucode/state.json",
        ".codex/config.toml",
        ".codex/auth.json",
        ".codex/tmp/keep.txt",
        ".codex/tmp/arg0-linux-other/keep.txt",
    ],
)
def test_codex_snapshot_detects_persistent_file_changes(tmp_path, relative_path):
    session = SimpleNamespace(home=tmp_path)
    before = codex_state_and_agent_files(session)
    path = tmp_path / relative_path
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"before")

    added = codex_state_and_agent_files(session)
    key = str(path.relative_to(tmp_path))
    assert added == {**before, key: b"before"}
    path.write_bytes(b"after!")
    changed = codex_state_and_agent_files(session)
    assert changed == {**before, key: b"after!"}
    assert changed != added
    path.unlink()
    assert codex_state_and_agent_files(session) == before


def test_codex_snapshot_excludes_only_expected_control_plane_cache(tmp_path):
    session = SimpleNamespace(home=tmp_path)
    (tmp_path / ".ucode").mkdir(exist_ok=True)
    for name in ("refresh_ts.json", "managed-config.json", "state.json"):
        (tmp_path / ".ucode" / name).write_bytes(b"state")

    assert codex_state_and_agent_files(session) == {str(Path(".ucode/state.json")): b"state"}
