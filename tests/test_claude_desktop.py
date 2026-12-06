"""Filesystem contract tests for Claude Desktop profile configuration."""

from __future__ import annotations

import json
import os
import shlex
import stat
import subprocess
import sys
import uuid
from pathlib import Path
from types import SimpleNamespace

import pytest

from ucode.agents.desktop import claude as desktop
from ucode.agents.desktop import claude_config as desktop_config
from ucode.os_compatibility import subprocess_cross_os


def _uuid() -> str:
    return str(uuid.uuid4())


def _write_json(path: Path, payload: object) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")


def _configure(
    state_path: Path,
    *,
    workspace: str = "https://workspace.example",
    models: tuple[str, ...] = ("databricks/anthropic/claude-sonnet-4", "openai/gpt-oss"),
    profile_key: str | None = None,
) -> desktop.ConfigureResult:
    return desktop.configure_claude_desktop(
        model_ids=models,
        base_url=f"{workspace}/ai-gateway/anthropic",
        helper_command="/Applications/Unity Gateway/bin/ug with spaces",
        helper_args=(
            "claude-desktop-auth",
            "--host",
            "host",
            "--profile",
            profile_key or "selectedprofile",
        ),
        state_path=state_path,
        profile_key=profile_key,
    )


def _read(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def test_render_profile_uses_exact_owned_fields_and_full_model_ids(tmp_path: Path) -> None:
    profile = desktop.render_profile(
        model_ids=("databricks/anthropic/claude-sonnet-4", "openai/gpt-oss-120b"),
        base_url="https://workspace.example/ai-gateway/anthropic",
        helper_command=tmp_path / "Program Files" / "Unity Gateway" / "ug",
        helper_args=("claude-desktop-auth", "--host", "host", "--profile", "selectedprofile"),
    )

    assert profile == {
        "inferenceProvider": "gateway",
        "inferenceGatewayBaseUrl": "https://workspace.example/ai-gateway/anthropic",
        "inferenceGatewayAuthScheme": "bearer",
        "inferenceCredentialKind": "helper-script",
        "inferenceCredentialHelper": str(tmp_path / "Program Files" / "Unity Gateway" / "ug"),
        "inferenceCredentialHelperArgs": [
            "claude-desktop-auth",
            "--host",
            "host",
            "--profile",
            "selectedprofile",
        ],
        "inferenceCredentialHelperTtlSec": 900,
        "inferenceCredentialHelperTimeoutSec": 300,
        "inferenceCredentialHelperSilentRefreshEnabled": True,
        "modelDiscoveryEnabled": False,
        "toolSearchEnabled": True,
        "inferenceModels": [
            {"name": "databricks/anthropic/claude-sonnet-4"},
            {"name": "openai/gpt-oss-120b"},
        ],
        "claudeAiImport": {"enabled": True},
    }
    assert "defaultModel" not in profile
    assert "inferenceGatewayCustomHeaders" not in profile


def test_render_profile_accepts_custom_headers(tmp_path: Path) -> None:
    profile = desktop.render_profile(
        model_ids=("system.ai.claude-opus-5-5",),
        base_url="https://workspace.example/ai-gateway/anthropic",
        helper_command=tmp_path / "ug",
        helper_args=("auth-helper",),
        custom_headers={"x-fake-header": "foo"},
    )

    assert profile["inferenceCustomHeaders"] == {"x-fake-header": "foo"}
    assert "alwaysStartWithDefaultModel" not in profile
    assert profile["inferenceModels"] == [{"name": "system.ai.claude-opus-5-5"}]


def test_render_profile_uses_refreshing_otel_helper_without_storing_credentials(tmp_path):
    profile = desktop.render_profile(
        model_ids=("system.ai.claude-sonnet-5",),
        base_url="https://workspace.example/ai-gateway/anthropic",
        helper_command=tmp_path / "ug",
        helper_args=("auth-helper",),
        otel_endpoint="https://workspace.example/ai-gateway/otel",
        otel_headers_helper=tmp_path / "otel-headers.sh",
    )

    assert {key: value for key, value in profile.items() if key.startswith("otlp")} == {
        "otlpEndpoint": "https://workspace.example/ai-gateway/otel",
        "otlpProtocol": "http/protobuf",
        "otlpHeadersHelper": str(tmp_path / "otel-headers.sh"),
        "otlpTracesEnabled": True,
    }
    assert "Authorization" not in json.dumps(profile)


def test_native_otel_helper_returns_current_headers_on_each_invocation(tmp_path):
    helper = tmp_path / (
        "headers with spaces.cmd" if sys.platform == "win32" else "headers with spaces.sh"
    )
    helper.write_bytes(
        desktop_config.render_otel_helper(
            [
                sys.executable,
                "-m",
                "ucode.cli",
                "otel-headers",
                "--host",
                "https://workspace.example",
                "--profile",
                "selected & profile",
            ],
            windows=sys.platform == "win32",
        ).encode("utf-8")
    )
    helper.chmod(0o700)
    env = {
        **os.environ,
        "HOME": str(tmp_path),
        "USERPROFILE": str(tmp_path),
        "PYTHONPATH": str(Path(__file__).resolve().parents[1] / "src"),
    }
    command = (
        [os.environ.get("COMSPEC", "cmd.exe"), "/d", "/c", str(helper)]
        if sys.platform == "win32"
        else [str(helper)]
    )
    for token in ("first-component-token", "rotated-component-token"):
        result = subprocess_cross_os.run(
            command,
            env={**env, "DATABRICKS_BEARER": token},
            capture_output=True,
            text=True,
            stdin=subprocess.DEVNULL,
            timeout=30,
        )
        assert result.returncode == 0, result.stderr
        assert json.loads(result.stdout) == {"Authorization": f"Bearer {token}"}
    assert "component-token" not in helper.read_text()


def test_posix_otel_helper_preserves_literal_shell_arguments(tmp_path):
    arguments = ["spaces & $HOME; 'quoted'", "line\nbreak", "100% !value!"]
    command = [str(tmp_path / "python with spaces"), "otel-headers", *arguments]
    helper = desktop_config.render_otel_helper(command, windows=False)
    assert helper.startswith("#!/bin/sh\nexec ")
    assert shlex.split(helper.removeprefix("#!/bin/sh\nexec ")) == command


def test_native_otel_helper_preserves_arguments_and_child_failure(tmp_path):
    windows = sys.platform == "win32"
    helper = tmp_path / ("headers with spaces.cmd" if windows else "headers with spaces.sh")
    legacy_code_page = "@echo off\r\nchcp 437 >nul\r\n" if windows else ""
    arguments = [
        "spaces in profile",
        "profilé-工作区",
        "a&b|c<d>e^f(ghi)",
        "%UG_WRAPPER_TEST%",
        "bang!",
        "'quoted'",
        "C:\\dir\\",
        "profile\\\\",
        "after trailing backslashes",
    ]
    helper.write_bytes(
        (
            legacy_code_page
            + desktop_config.render_otel_helper(
                [
                    sys.executable,
                    "-c",
                    "import json,sys;print(json.dumps(sys.argv[1:]))",
                    *arguments,
                ],
                windows=windows,
            )
        ).encode("utf-8")
    )
    helper.chmod(0o700)
    command = (
        [os.environ.get("COMSPEC", "cmd.exe"), "/d", "/c", str(helper)]
        if windows
        else [str(helper)]
    )
    result = subprocess_cross_os.run(
        command,
        env={**os.environ, "UG_WRAPPER_TEST": "must not expand"},
        capture_output=True,
        text=True,
        stdin=subprocess.DEVNULL,
        timeout=10,
    )
    assert result.returncode == 0, result.stderr
    assert json.loads(result.stdout) == arguments

    helper.write_bytes(
        desktop_config.render_otel_helper(
            [sys.executable, "-c", "import sys;sys.stderr.write('Refresh failed');sys.exit(7)"],
            windows=windows,
        ).encode("utf-8")
    )
    result = subprocess_cross_os.run(
        command,
        capture_output=True,
        text=True,
        stdin=subprocess.DEVNULL,
        timeout=10,
    )
    assert result.returncode == 7
    assert result.stdout == ""
    assert result.stderr == "Refresh failed"


def test_windows_otel_helper_quotes_all_args_and_disables_expansion():
    assert desktop_config.render_otel_helper(
        [r"C:\Program Files\Python!\python.exe", "--profile", "a&b|c<d>e^f(ghi)%NAME%!"],
        windows=True,
    ) == (
        "@echo off\r\nsetlocal DisableDelayedExpansion\r\nchcp 65001 >nul\r\n"
        '"C:\\Program Files\\Python!\\python.exe" "--profile" "a&b|c<d>e^f(ghi)%%NAME%%!"\r\n'
    )


def test_windows_otel_helper_escapes_trailing_backslashes():
    helper = desktop_config.render_otel_helper(
        ["python.exe", "--profile", "profile\\", "C:\\dir\\\\", "last"], windows=True
    )

    assert helper.splitlines()[-1] == (
        '"python.exe" "--profile" "profile\\\\" "C:\\dir\\\\\\\\" "last"'
    )


@pytest.mark.parametrize("argument", ['bad" & exit', "bad\rline", "bad\nline", "bad\0value"])
def test_windows_otel_helper_rejects_unsafe_batch_arguments(argument):
    with pytest.raises(desktop.ClaudeDesktopError, match="invalid characters"):
        desktop_config.render_otel_helper(["python.exe", argument], windows=True)


def test_render_profile_names_the_claude_model_behind_gateway_ids(tmp_path):
    model_ids = ["system.ai.claude-opus-5-5", "custom-model", "system.ai.claude-opus-5-5"]
    behaves_as = {model_ids[0]: "claude-opus-5-5", "not-listed": "claude-haiku-4-5"}

    profile = desktop.render_profile(
        model_ids=model_ids,
        model_id_to_display_name={model_ids[0]: "Claude Opus 5.5"},
        model_id_to_behaves_as=behaves_as,
        base_url="https://workspace.example/ai-gateway/anthropic",
        helper_command=tmp_path / "ug",
        helper_args=("auth-helper",),
    )

    opus = {
        "name": model_ids[0],
        "labelOverride": "Claude Opus 5.5",
        "behavesAs": "claude-opus-5-5",
    }
    assert profile["inferenceModels"] == [opus, {"name": "custom-model"}, opus]


def test_render_profile_uses_catalog_labels_without_changing_routing_ids(tmp_path):
    model_ids = ["system.ai.claude-sonnet-5", "custom/claude-opus-5", "claude-haiku-4-5"]
    model_ids.append(model_ids[0])
    display_names = {
        model_ids[0]: "Claude Sonnet 5 — Fast",
        model_ids[1]: "",
        "not-in-catalog": "Unused label",
    }
    original_names = dict(display_names)

    profile = desktop.render_profile(
        model_ids=model_ids,
        model_id_to_display_name=display_names,
        base_url="https://workspace.example/ai-gateway/anthropic",
        helper_command=tmp_path / "ug",
        helper_args=("auth-helper",),
    )

    assert profile["inferenceModels"] == [
        {"name": model_ids[0], "labelOverride": "Claude Sonnet 5 — Fast"},
        {"name": model_ids[1]},
        {"name": model_ids[2]},
        {"name": model_ids[0], "labelOverride": "Claude Sonnet 5 — Fast"},
    ]
    assert display_names == original_names
    display_names[model_ids[0]] = "Changed later"
    assert profile["inferenceModels"][0]["labelOverride"] == "Claude Sonnet 5 — Fast"


def test_render_profile_preserves_model_order_duplicates_and_literal_helper_args(tmp_path):
    model_ids = ["model-b", "model-a", "model-b"]
    helper_args = ["auth-helper", "--profile", "profile with spaces"]
    headers = {"x-team": "aig"}

    profile = desktop.render_profile(
        model_ids=model_ids,
        base_url="https://workspace.example/ai-gateway/anthropic",
        helper_command=tmp_path / "ug",
        helper_args=helper_args,
        custom_headers=headers,
    )
    model_ids.append("later-model")
    helper_args.append("later-arg")
    headers["x-team"] = "changed"

    assert profile["inferenceModels"] == [
        {"name": "model-b"},
        {"name": "model-a"},
        {"name": "model-b"},
    ]
    assert profile["inferenceCredentialHelperArgs"] == [
        "auth-helper",
        "--profile",
        "profile with spaces",
    ]
    assert profile["inferenceCustomHeaders"] == {"x-team": "aig"}


def test_writer_rejects_concurrent_changes_without_overwrite(tmp_path):
    path = tmp_path / "profile.json"
    path.write_bytes(b"changed")
    with pytest.raises(desktop.ClaudeDesktopConflictError, match="changed during setup"):
        desktop_config.write_configuration([(path, b"original", b'{"new": true}', 0o600)])
    assert path.read_bytes() == b"changed"


@pytest.mark.parametrize("contents", [b'{"enabled": true}', b"#!/bin/sh\nexit 0\n", b"\xff\x00"])
@pytest.mark.parametrize("mode", [0o600, 0o700])
def test_writer_uses_explicit_permissions_independently_of_contents(tmp_path, contents, mode):
    path = tmp_path / "nested" / "helper.cmd"
    assert desktop_config.write_configuration([(path, None, contents, mode)])
    assert path.read_bytes() == contents
    if os.name != "nt":
        assert stat.S_IMODE(path.stat().st_mode) == mode
    assert path.stat().st_mode & stat.S_IWUSR
    assert not desktop_config.write_configuration([(path, contents, contents, mode)])

    assert desktop_config.write_configuration([(path, contents, None, mode)])
    assert not path.exists()


@pytest.fixture(params=["darwin", "win32", "linux"])
def native_directory(request, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    home = tmp_path / "home"
    local_app_data = tmp_path / "relocated local app data"
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("USERPROFILE", str(home))
    monkeypatch.setenv("LOCALAPPDATA", str(local_app_data))
    monkeypatch.setattr(desktop, "sys", SimpleNamespace(platform=request.param))
    monkeypatch.setattr(desktop, "_claude_desktop_installed", lambda: False)
    roots = {
        "darwin": home / "Library" / "Application Support" / "Claude-3p",
        "win32": local_app_data / "Claude-3p",
        "linux": home / ".config" / "Claude-3p",
    }
    return roots[request.param] / "configLibrary"


@pytest.fixture
def directory(native_directory: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    native_directory.parent.mkdir(parents=True)
    monkeypatch.setattr(desktop, "_claude_desktop_installed", lambda: True)
    return native_directory
