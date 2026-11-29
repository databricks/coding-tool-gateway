"""Native file references: local preview, caller-authorized downloads, and parsing failures."""

from __future__ import annotations

import base64
import copy
from types import SimpleNamespace

import pytest

from ucode import native_config_files as files

WS = "https://example.cloud.databricks.com"
WORKSPACE_FILE = "/Workspace/Coding Agent Configuration/settings.json"


def _manifest(tool="claude", **native):
    variant = "claude_code" if tool == "claude" else "codex"
    return {"name": "coding-agent-configs/policy", "enabled_agents": {tool: {variant: native}}}


def _resolve(manifest, **kwargs):
    return files.resolve_native_config_files(manifest, WS, agents=["claude", "codex"], **kwargs)


def _remote(monkeypatch, download):
    # The SDK is the external file transport. The resolver and parsers remain real.
    monkeypatch.setattr(
        "databricks.sdk.WorkspaceClient",
        lambda **kwargs: SimpleNamespace(
            config=SimpleNamespace(workspace_id="stale"),
            api_client=SimpleNamespace(do=lambda method, url, **kwargs: download()),
        ),
    )


@pytest.mark.parametrize(
    ("tool", "role", "reference", "filename", "content", "expected"),
    [
        (
            "claude",
            "managed_settings",
            "managed_settings_json",
            "managed-settings.json",
            '{"cleanupPeriodDays": 14, "language": "日本語"}',
            {"cleanupPeriodDays": 14, "language": "日本語"},
        ),
        (
            "codex",
            "config",
            "config_toml",
            "config.toml",
            'file_opener = "none"\n[features]\nweb_search = false\n',
            {"file_opener": "none", "features": {"web_search": False}},
        ),
        (
            "codex",
            "requirements",
            "requirements_toml",
            "requirements.toml",
            'allowed_sandbox_modes = ["read-only", "workspace-write"]',
            {"allowed_sandbox_modes": ["read-only", "workspace-write"]},
        ),
    ],
)
def test_local_preview_resolves_relative_to_the_draft(
    tmp_path, monkeypatch, tool, role, reference, filename, content, expected
):
    draft_dir = tmp_path / "draft"
    draft_dir.mkdir()
    (draft_dir / filename).write_text(content, encoding="utf-8")
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(
        "databricks.sdk.WorkspaceClient", lambda **kw: pytest.fail("local preview authenticated")
    )
    original = _manifest(tool, **{reference: filename})
    before = copy.deepcopy(original)

    resolved = _resolve(original, source=str(draft_dir / "draft.json"))

    variant = "claude_code" if tool == "claude" else "codex"
    assert resolved["enabled_agents"][tool][variant] == {role: expected}
    assert original == before


def test_remote_files_are_refetched_at_the_same_path(monkeypatch):
    responses = iter([b'{"cleanupPeriodDays": 14}', b'{"cleanupPeriodDays": 7}'])

    def download():
        return {"path": WORKSPACE_FILE, "content": base64.b64encode(next(responses)).decode()}

    _remote(monkeypatch, download)
    manifest = _manifest(managed_settings_json=WORKSPACE_FILE)
    first = _resolve(manifest, token="test-token")
    second = _resolve(manifest, token="test-token")
    assert first["enabled_agents"]["claude"]["claude_code"]["managed_settings"] == {
        "cleanupPeriodDays": 14
    }
    assert second["enabled_agents"]["claude"]["claude_code"]["managed_settings"] == {
        "cleanupPeriodDays": 7
    }


@pytest.mark.parametrize(
    "path",
    [
        "",
        "/Workspace",
        "/Workspace/",
        "/Workspace/../x",
        "/Workspace//x",
        "/Workspace/./x",
        "/Workspace/a\\b",
        "/Workspace/a\n",
        "/Volumes/c/s/v/settings.json",
        "https://other.example/settings.json",
        "local.json",
        None,
        12,
    ],
)
def test_published_paths_must_identify_a_canonical_workspace_file(path, monkeypatch):
    _remote(monkeypatch, lambda: pytest.fail("invalid reference was downloaded"))
    with pytest.raises(ValueError, match="agent_native_config.claude_code.managed_settings_json"):
        _resolve(_manifest(managed_settings_json=path), token="test-token")


@pytest.mark.parametrize(
    "tool,role,reference",
    [
        ("claude", "managed_settings", "managed_settings_json"),
        ("codex", "config", "config_toml"),
        ("codex", "requirements", "requirements_toml"),
    ],
)
def test_inline_and_file_for_one_role_are_rejected(tool, role, reference):
    with pytest.raises(ValueError, match="choose inline"):
        _resolve(_manifest(tool, **{role: {}, reference: WORKSPACE_FILE}))


@pytest.mark.parametrize(
    "tool,role,reference,content",
    [
        ("claude", "managed_settings", "managed_settings_json", b"[1]"),
        ("claude", "managed_settings", "managed_settings_json", b"{"),
        ("claude", "managed_settings", "managed_settings_json", b'{"a": NaN}'),
        ("claude", "managed_settings", "managed_settings_json", b"\xff"),
        ("codex", "config", "config_toml", b"[broken"),
        ("codex", "requirements", "requirements_toml", b"x = null"),
    ],
)
def test_malformed_native_files_fail_with_the_field_and_path(
    tmp_path, tool, role, reference, content
):
    native = tmp_path / "native"
    native.write_bytes(content)
    with pytest.raises(ValueError, match=f"{reference}.*native"):
        _resolve(_manifest(tool, **{reference: str(native)}), source=str(tmp_path / "draft.json"))


def test_local_file_size_is_bounded(tmp_path):
    native = tmp_path / "large.json"
    native.write_bytes(b" " * (files.MAX_NATIVE_CONFIG_FILE_BYTES + 1))
    with pytest.raises(ValueError, match="exceeds"):
        _resolve(_manifest(managed_settings_json=str(native)), source=str(tmp_path / "draft.json"))


def test_remote_size_is_bounded(monkeypatch):
    content = base64.b64encode(b" " * (files.MAX_NATIVE_CONFIG_FILE_BYTES + 1)).decode()
    _remote(monkeypatch, lambda: {"path": WORKSPACE_FILE, "content": content})
    with pytest.raises(ValueError, match="exceeds"):
        _resolve(_manifest(managed_settings_json=WORKSPACE_FILE), token="test-token")


def test_permission_failure_preserves_the_input(monkeypatch):
    from databricks.sdk.errors import PermissionDenied

    def denied():
        raise PermissionDenied("File read permission is required")

    _remote(monkeypatch, denied)
    manifest = _manifest(managed_settings_json=WORKSPACE_FILE)
    before = copy.deepcopy(manifest)
    with pytest.raises(OSError, match="File read permission"):
        _resolve(manifest, token="test-token")
    assert manifest == before


def test_missing_local_file_is_a_draft_error(tmp_path):
    with pytest.raises(ValueError, match="missing.json"):
        _resolve(
            _manifest(managed_settings_json="missing.json"), source=str(tmp_path / "draft.json")
        )


def test_unselected_agent_files_are_not_read():
    result = files.resolve_native_config_files(
        _manifest(managed_settings_json=WORKSPACE_FILE), WS, agents=["codex"]
    )
    assert result == _manifest(managed_settings_json=WORKSPACE_FILE)


def test_inline_settings_and_a_different_file_role_can_coexist(tmp_path):
    native = tmp_path / "requirements.toml"
    native.write_text('allowed_approval_policies = ["on-request"]')
    manifest = _manifest("codex", config={"file_opener": "none"}, requirements_toml=str(native))
    result = _resolve(manifest, source=str(tmp_path / "draft.json"))
    assert result["enabled_agents"]["codex"]["codex"] == {
        "config": {"file_opener": "none"},
        "requirements": {"allowed_approval_policies": ["on-request"]},
    }


@pytest.mark.parametrize("response", [{}, [], {"content": None}, {"content": "invalid base64!"}])
def test_invalid_download_response_preserves_the_manifest(monkeypatch, response):
    _remote(monkeypatch, lambda: response)
    manifest = _manifest(managed_settings_json=WORKSPACE_FILE)
    before = copy.deepcopy(manifest)
    with pytest.raises(ValueError):
        _resolve(manifest, token="test-token")
    assert manifest == before


def test_published_files_require_a_config_name(monkeypatch):
    _remote(monkeypatch, lambda: pytest.fail("nameless config downloaded a file"))
    manifest = _manifest(managed_settings_json=WORKSPACE_FILE)
    del manifest["name"]
    with pytest.raises(ValueError, match="configuration name"):
        _resolve(manifest, token="test-token")


@pytest.mark.parametrize(
    "tool,reference,role,content,expected",
    [
        (
            "claude",
            "managed_settings_json",
            "CODING_AGENT_NATIVE_FILE_ROLE_CLAUDE_MANAGED_SETTINGS_JSON",
            b'{"language":"French"}',
            {"language": "French"},
        ),
        (
            "codex",
            "config_toml",
            "CODING_AGENT_NATIVE_FILE_ROLE_CODEX_CONFIG_TOML",
            b'file_opener = "none"',
            {"file_opener": "none"},
        ),
        (
            "codex",
            "requirements_toml",
            "CODING_AGENT_NATIVE_FILE_ROLE_CODEX_REQUIREMENTS_TOML",
            b'allowed_sandbox_modes = ["read-only"]',
            {"allowed_sandbox_modes": ["read-only"]},
        ),
    ],
)
def test_download_is_scoped_to_the_published_config_and_role(
    monkeypatch, tool, reference, role, content, expected
):
    requests = []

    def request(method, url, **kwargs):
        requests.append((method, url, kwargs))
        return {"path": WORKSPACE_FILE, "content": base64.b64encode(content).decode()}

    monkeypatch.setattr(
        "databricks.sdk.WorkspaceClient",
        lambda **kwargs: SimpleNamespace(
            config=SimpleNamespace(workspace_id=""), api_client=SimpleNamespace(do=request)
        ),
    )
    result = _resolve(_manifest(tool, **{reference: WORKSPACE_FILE}), token="test-token")
    variant, roles = files._NATIVE_FILE_ROLES[tool]
    native_role = next(key for key, value in roles.items() if value == reference)
    assert result["enabled_agents"][tool][variant][native_role] == expected
    assert requests[0][0:2] == (
        "GET",
        f"/api/ai-gateway/v2/coding-agent-configs/policy/native-files/{role}",
    )


@pytest.mark.parametrize("returned_path", [None, "/Workspace/replacement.json"])
def test_changed_or_missing_source_path_stops_before_materializing(monkeypatch, returned_path):
    _remote(
        monkeypatch,
        lambda: {
            "path": returned_path,
            "content": base64.b64encode(b'{"language":"French"}').decode(),
        },
    )
    manifest = _manifest(managed_settings_json=WORKSPACE_FILE)
    before = copy.deepcopy(manifest)
    with pytest.raises(OSError, match="reference changed"):
        _resolve(manifest, token="test-token")
    assert manifest == before
