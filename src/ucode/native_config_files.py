"""Resolve file-backed native agent settings before building a managed installation.

Published UC ``AGENT_CONFIG`` configurations reference Unity Catalog Volume files
(``/Volumes/<catalog>/<schema>/<volume>/<path>``) downloaded via the Databricks Files API
under the configuring principal's identity. Draft previews (``--from-file``) read local files
relative to the draft without authenticating to a workspace.
"""

from __future__ import annotations

import copy
import json
import tomllib
from pathlib import Path

from ucode.databricks import download_uc_volume_file

MAX_NATIVE_CONFIG_FILE_BYTES = 1024 * 1024
_NATIVE_FILE_ROLES = {
    "claude": ("claude_code", {"managed_settings": "managed_settings_json"}),
    "codex": ("codex", {"config": "config_toml", "requirements": "requirements_toml"}),
}


def validate_uc_volume_file_path(path: object) -> str:
    """Return a canonical UC Volume file path or raise ValueError."""
    if not isinstance(path, str) or len(path) > 4096 or "\\" in path:
        raise ValueError(
            "expected /Volumes/<catalog>/<schema>/<volume>/<file> without empty, . or .. segments"
        )
    if any(ord(char) < 32 or ord(char) == 127 for char in path):
        raise ValueError(
            "expected /Volumes/<catalog>/<schema>/<volume>/<file> without control characters"
        )
    parts = path.split("/")
    # /Volumes/<catalog>/<schema>/<volume>/<file...> -> at least 6 parts (leading empty + 5 segments)
    if (
        not path.startswith("/Volumes/")
        or len(parts) < 6
        or any(part in ("", ".", "..") for part in parts[1:])
    ):
        raise ValueError(
            "expected /Volumes/<catalog>/<schema>/<volume>/<file> without empty, . or .. segments"
        )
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
    """Materialize selected agents' file-backed native settings into a copy of a manifest.

    Each role accepts either inline settings or a UC Volume file path. All downloads and parsing
    finish before the caller touches any local settings file. No file cache is used so explicit
    configure always sees same-path edits. Raises ValueError for invalid paths/syntax and OSError
    for unreadable or missing remote files.
    """
    result = copy.deepcopy(manifest)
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
                    validate_uc_volume_file_path(path)
                    if token is None:
                        raise OSError(
                            f"workspace credentials are required to read native config file {path}"
                        )
                    downloaded, reason = download_uc_volume_file(
                        workspace,
                        token,
                        path,
                        max_bytes=MAX_NATIVE_CONFIG_FILE_BYTES,
                    )
                    if downloaded is None:
                        raise OSError(reason or f"failed to download {path}")
                    data = downloaded
                native[role] = _parse_native_file(data, variant)
                del native[reference]
            except (
                UnicodeDecodeError,
                json.JSONDecodeError,
                tomllib.TOMLDecodeError,
                ValueError,
            ) as exc:
                raise ValueError(f"{field} ({path}): {exc}") from exc
            except OSError as exc:
                raise OSError(f"{field} ({path}): {exc}") from exc
    return result
