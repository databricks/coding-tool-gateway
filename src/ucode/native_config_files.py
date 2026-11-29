"""Resolve native settings files before building a managed installation.

Published configurations reference Workspace files read through the CAC API as the configuring principal.
Draft previews read local files relative to the draft, without authenticating to a workspace.
"""

from __future__ import annotations

import base64
import copy
import json
import tomllib
from pathlib import Path
from urllib.parse import quote

from ucode.workspace import workspace_headers

MAX_NATIVE_CONFIG_FILE_BYTES = 1024 * 1024
_NATIVE_FILE_ROLES = {
    "claude": ("claude_code", {"managed_settings": "managed_settings_json"}),
    "codex": ("codex", {"config": "config_toml", "requirements": "requirements_toml"}),
}


def validate_workspace_file_path(path: object) -> str:
    """Return a canonical Workspace file path or raise ValueError."""
    if (
        not isinstance(path, str)
        or len(path) > 4096
        or not path.startswith("/Workspace/")
        or len(path.split("/")) < 3
        or any(part in ("", ".", "..") for part in path.split("/")[1:])
        or "\\" in path
        or any(ord(char) < 32 or ord(char) == 127 for char in path)
    ):
        raise ValueError("expected /Workspace/<file> without empty, . or .. segments")
    return path


def _reject_json_constant(value: str) -> None:
    raise ValueError(f"{value} is not a JSON value")


def _parse_native_file(data: bytes, variant: str) -> dict:
    if len(data) > MAX_NATIVE_CONFIG_FILE_BYTES:
        raise ValueError(f"file exceeds {MAX_NATIVE_CONFIG_FILE_BYTES} bytes")
    text = data.decode("utf-8")
    parsed = (
        json.loads(text, parse_constant=_reject_json_constant)
        if variant == "claude_code"
        else tomllib.loads(text)
    )
    if not isinstance(parsed, dict):
        raise ValueError("expected a JSON object")
    return parsed


def resolve_native_config_files(
    manifest: dict,
    workspace: str,
    *,
    agents: list[str],
    token: str | None = None,
    source: str | None = None,
) -> dict:
    """Materialize selected agents' files into a copy of a normalized configuration.

    Each role accepts either inline settings or a file. All reads and parsing finish before the
    caller writes settings. No file cache is used, so explicit configure sees same-path edits.
    ValueError reports invalid input; OSError reports a failed remote download.
    """
    result = copy.deepcopy(manifest)
    client = None
    for tool in agents:
        entry = (result.get("enabled_agents") or {}).get(tool)
        if not isinstance(entry, dict) or tool not in _NATIVE_FILE_ROLES:
            continue
        variant, roles = _NATIVE_FILE_ROLES[tool]
        native = entry.get(variant)
        if not isinstance(native, dict):
            continue
        for role, reference in roles.items():
            if reference not in native:
                continue
            field = f"agent_native_config.{variant}.{reference}"
            path = native[reference]
            if role in native:
                raise ValueError(f"{field}: choose inline {role} or {reference}, not both")
            if not isinstance(path, str) or not path.strip() or "\x00" in path:
                raise ValueError(f"{field}: expected a non-empty file path")
            try:
                if source is not None:
                    local = Path(path).expanduser()
                    if not local.is_absolute():
                        local = Path(source).expanduser().absolute().parent / local
                    with local.open("rb") as stream:
                        data = stream.read(MAX_NATIVE_CONFIG_FILE_BYTES + 1)
                else:
                    validate_workspace_file_path(path)
                    name = manifest.get("name")
                    if (
                        not isinstance(name, str)
                        or not name.startswith("coding-agent-configs/")
                        or len(name.split("/")) != 2
                        or name.split("/")[1] in ("", ".", "..")
                    ):
                        raise ValueError(
                            "published file references require a coding agent configuration name"
                        )
                    if client is None:
                        if token is None:
                            raise OSError("workspace credentials are required to read native files")
                        from databricks.sdk import WorkspaceClient

                        selection = workspace_headers(workspace)
                        client = WorkspaceClient(
                            host=workspace,
                            token=token,
                            auth_type="pat",
                            custom_headers=selection,
                        )
                        # Pin the selected workspace even when the environment contains another ID.
                        client.config.workspace_id = selection.get("X-Databricks-Workspace-Id", "")
                    from databricks.sdk.errors import DatabricksError

                    try:
                        api_role = {
                            "managed_settings_json": "CODING_AGENT_NATIVE_FILE_ROLE_CLAUDE_MANAGED_SETTINGS_JSON",
                            "config_toml": "CODING_AGENT_NATIVE_FILE_ROLE_CODEX_CONFIG_TOML",
                            "requirements_toml": "CODING_AGENT_NATIVE_FILE_ROLE_CODEX_REQUIREMENTS_TOML",
                        }[reference]
                        response = client.api_client.do(
                            "GET",
                            f"/api/ai-gateway/v2/coding-agent-configs/{quote(name.split('/')[1], safe='')}"
                            f"/native-files/{api_role}",
                            headers=workspace_headers(workspace),
                        )
                        if not isinstance(response, dict):
                            raise ValueError("CAC file download returned an invalid response")
                        content = response.get("content")
                        if not isinstance(content, str):
                            raise ValueError("CAC file download returned no content")
                        if len(content) > ((MAX_NATIVE_CONFIG_FILE_BYTES + 2) // 3) * 4:
                            raise ValueError(f"file exceeds {MAX_NATIVE_CONFIG_FILE_BYTES} bytes")
                        data = base64.b64decode(content, validate=True)
                        if response.get("path") != path:
                            raise OSError(
                                "The published native file reference changed. Run configure again."
                            )
                    except DatabricksError as exc:
                        raise OSError(str(exc)) from exc
                    except OSError as exc:
                        from ucode.databricks import _network_error_reason

                        raise OSError(_network_error_reason(exc)) from exc
                native[role] = _parse_native_file(data, variant)
            except (ValueError, UnicodeError, OSError) as exc:
                message = f"{field} ({path}): {exc}"
                if isinstance(exc, OSError) and source is None:
                    raise OSError(message) from exc
                raise ValueError(message) from exc
            del native[reference]
    return result
