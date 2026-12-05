"""End-to-end integration tests that require a live Databricks workspace.

Run with:
    UCODE_TEST_WORKSPACE=https://your-workspace.databricks.com uv run pytest tests/test_e2e.py -v

All tests in this file are skipped automatically when the env var is not set.
The agent-launch tests are also skipped per-agent/model when the binary is not
installed or no models are available.
"""

from __future__ import annotations

import atexit
import dataclasses
import json
import os
import secrets
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from urllib import error as urllib_error
from urllib import request as urllib_request

import pytest

from tests.conftest import e2e_state_for
from tests.e2e_diagnostics import sanitize
from tests.pi_timeout_diagnostics import run_pi
from ucode.agents.request_tags import request_tags_header_value
from ucode.constants import AI_GATEWAY_REQUEST_TAGS_ENV_VAR, AI_GATEWAY_REQUEST_TAGS_HEADER
from ucode.databricks import (
    build_shared_base_urls,
    build_tool_base_url,
    fetch_codex_models,
    fetch_gemini_models,
    fetch_unity_gateway_claude_models,
    has_valid_databricks_auth,
    is_model_provider_feature_unavailable,
    list_model_provider_services,
    list_tool_provider_services,
    probe_unity_gateway_capabilities,
    service_usable_for_tool,
    workspace_hostname,
)
from ucode.os_compatibility import subprocess_cross_os
from ucode.ui import normalize_workspace_url

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _ws() -> str:
    raw = os.environ.get("UCODE_TEST_WORKSPACE", "").strip().rstrip("/")
    return normalize_workspace_url(raw) if raw else ""


@pytest.fixture(autouse=True)
def _real_command_resolution(_isolate_ucode_state, monkeypatch):
    # Unit tests stub out Windows shim lookup; live tests need the installed agent CLIs.
    monkeypatch.setattr(subprocess_cross_os, "shutil", shutil)


def _set_launch_case_tag(monkeypatch) -> str:
    """Set one fresh per-attempt case tag, preserving valid inherited tags.

    The single case-tag mechanism for every launch test: the tag sent to the
    gateway equals the ID printed in diagnostics and failure messages.
    """
    case_id = secrets.token_hex(12)
    inherited_tags = json.loads(request_tags_header_value(os.environ) or "{}")
    monkeypatch.setenv(
        AI_GATEWAY_REQUEST_TAGS_ENV_VAR,
        json.dumps({**inherited_tags, "ug_ci_case": case_id}),
    )
    print(f"ug_ci_case={case_id}", flush=True)
    return case_id


@pytest.fixture(autouse=True)
def _launch_case_tag(request, monkeypatch):
    if request.node.originalname not in _PER_MODEL_CASES and request.node.cls not in (
        TestOpencodeLaunch,
        TestGeminiAuthRecovery,
    ):
        return
    return _set_launch_case_tag(monkeypatch)


def _run_agent(
    cmd: list[str], env: dict | None = None, timeout: int = 60, *, pi_case=None
) -> subprocess.CompletedProcess:
    # The cross-OS helper resolves npm `.cmd` shims, which CreateProcess can't run by bare name.
    try:
        if pi_case is not None:
            return run_pi(cmd, env if env is not None else dict(os.environ), timeout, *pi_case)
        return subprocess_cross_os.run(
            cmd,
            capture_output=True,
            text=True,
            timeout=timeout,
            env=env,
            stdin=subprocess.DEVNULL,
        )
    except subprocess.TimeoutExpired as exc:
        for name, output in (("stdout", exc.stdout), ("stderr", exc.stderr)):
            text = sanitize(_timeout_output(output), env or dict(os.environ))
            print(f"partial {name}: {text[-4000:]!r}", file=sys.stderr, flush=True)
        raise


def _timeout_output(output: str | bytes | None) -> str:
    """Partial output from TimeoutExpired is bytes on POSIX but already text on Windows."""
    if isinstance(output, bytes):
        return output.decode("utf-8", errors="replace")
    return output or ""


def _codex_home_outside_tmp() -> Path:
    """Create a fresh CODEX_HOME under the user's home dir, registered for cleanup at exit.

    pytest's ``tmp_path`` lives under ``/tmp``; codex (>=0.134) refuses to create its helper
    binaries when ``CODEX_HOME`` is under a temporary dir, so launching codex from ``tmp_path``
    fails before doing anything. Rooting CODEX_HOME under ``$HOME`` sidesteps that guard."""
    home = Path(tempfile.mkdtemp(prefix=".ucode-e2e-codex-", dir=Path.home()))
    atexit.register(shutil.rmtree, home, ignore_errors=True)
    return home


def _launchable_model_items(models: dict) -> list[tuple[str, str]]:
    return [(family, model_id) for family, model_id in models.items() if model_id]


# ---------------------------------------------------------------------------
# Databricks auth / token
# ---------------------------------------------------------------------------


class TestDatabricksAuth:
    def test_has_valid_auth(self, e2e_workspace):
        assert has_valid_databricks_auth(e2e_workspace), (
            "No valid Databricks auth found. Run `databricks auth login` first."
        )

    def test_get_token_returns_non_empty_string(self, e2e_token):
        assert isinstance(e2e_token, str) and len(e2e_token) > 10


# ---------------------------------------------------------------------------
# Unity Gateway probe
# ---------------------------------------------------------------------------


class TestUnityGateway:
    def test_probe_unity_gateway_capabilities_does_not_raise(self, e2e_workspace, e2e_token):
        probe_unity_gateway_capabilities(e2e_workspace, e2e_token)

    def test_workspace_hostname_resolves(self, e2e_workspace):
        hostname = workspace_hostname(e2e_workspace)
        assert "." in hostname


# ---------------------------------------------------------------------------
# Model discovery
# ---------------------------------------------------------------------------


class TestModelDiscovery:
    def test_fetch_claude_models_returns_dict(self, e2e_workspace, e2e_token):
        models = fetch_unity_gateway_claude_models(e2e_workspace, e2e_token)
        assert isinstance(models, dict)
        assert models, "No Claude models found — is the Anthropic route enabled on this workspace?"

    def test_fetch_gemini_models_returns_list(self, e2e_workspace, e2e_token):
        models = fetch_gemini_models(e2e_workspace, e2e_token)
        assert isinstance(models, list)

    def test_fetch_codex_models_returns_list(self, e2e_workspace, e2e_token):
        models = fetch_codex_models(e2e_workspace, e2e_token)
        assert isinstance(models, list)


# ---------------------------------------------------------------------------
# Model Provider Services discovery
# ---------------------------------------------------------------------------


class TestModelProviderServicesDiscovery:
    def test_list_returns_services_or_skips_when_feature_off(self, e2e_workspace, e2e_token):
        services, reason = list_model_provider_services(e2e_workspace, e2e_token)
        if is_model_provider_feature_unavailable(reason):
            pytest.skip("Model Provider Service feature not enabled on this workspace")
        assert reason is None, f"listing failed: {reason}"
        assert isinstance(services, list)
        for svc in services:
            assert set(svc) >= {"name", "provider_type", "targets", "allow_all_targets"}
            # Names are stripped of the `model-provider-services/` API prefix.
            assert svc["name"] and "/" not in svc["name"]

    def test_tool_filter_matches_provider_type(self, e2e_workspace, e2e_token):
        services, reason = list_model_provider_services(e2e_workspace, e2e_token)
        if is_model_provider_feature_unavailable(reason):
            pytest.skip("Model Provider Service feature not enabled on this workspace")
        assert reason is None
        claude_names, _ = list_tool_provider_services("claude", e2e_workspace, e2e_token)
        codex_names, _ = list_tool_provider_services("codex", e2e_workspace, e2e_token)
        # claude routes through Anthropic and Bedrock services (Bedrock only when
        # it exposes Claude models); codex through OpenAI.
        assert set(claude_names) == {
            s["name"] for s in services if service_usable_for_tool("claude", s)
        }
        assert set(codex_names) == {
            s["name"] for s in services if service_usable_for_tool("codex", s)
        }


# ---------------------------------------------------------------------------
# URL builders
# ---------------------------------------------------------------------------


class TestUrlBuilders:
    def test_codex_url_contains_workspace(self, e2e_workspace):
        assert e2e_workspace in build_tool_base_url("codex", e2e_workspace)

    def test_claude_url_contains_workspace(self, e2e_workspace):
        assert e2e_workspace in build_tool_base_url("claude", e2e_workspace)

    def test_shared_base_urls_all_tools(self, e2e_workspace):
        urls = build_shared_base_urls(e2e_workspace)
        for tool in ("codex", "claude", "gemini", "opencode", "copilot", "pi"):
            assert tool in urls


# ---------------------------------------------------------------------------
# State round-trip
# ---------------------------------------------------------------------------


# ---------------------------------------------------------------------------
# Configure flow with user-selected subset
# ---------------------------------------------------------------------------
#
# Verifies that when the user picks a subset in the multi-select prompt,
# only those tools get configured and previously-configured tools are
# preserved in state["available_tools"].
# ---------------------------------------------------------------------------


class TestConfigureSubset:
    def _redirect_config_paths(self, monkeypatch, tmp_path):
        """Redirect every agent's config path into tmp_path so the test
        doesn't touch the developer's real ~/.codex, ~/.claude, etc."""
        import ucode.config_io as config_io_mod
        from ucode.agents import claude, codex, copilot, gemini, opencode, pi

        monkeypatch.setattr(config_io_mod, "APP_DIR", tmp_path)

        codex_dir = tmp_path / "codex_home" / ".codex"
        codex_dir.mkdir(parents=True, exist_ok=True)
        monkeypatch.setattr(codex, "CODEX_CONFIG_PATH", codex_dir / "ucode.config.toml")
        monkeypatch.setattr(codex, "CODEX_BACKUP_PATH", tmp_path / "codex.backup.toml")

        monkeypatch.setattr(claude, "CLAUDE_SETTINGS_PATH", tmp_path / "claude-settings.json")
        monkeypatch.setattr(claude, "CLAUDE_BACKUP_PATH", tmp_path / "claude.backup.json")

        monkeypatch.setattr(gemini, "GEMINI_ENV_PATH", tmp_path / "gemini-ucode.env")
        monkeypatch.setattr(gemini, "GEMINI_BACKUP_PATH", tmp_path / "gemini.backup")

        monkeypatch.setattr(opencode, "OPENCODE_CONFIG_PATH", tmp_path / "opencode.json")
        monkeypatch.setattr(opencode, "OPENCODE_BACKUP_PATH", tmp_path / "opencode.backup.json")

        monkeypatch.setattr(copilot, "COPILOT_ENV_PATH", tmp_path / ".copilot-env")
        monkeypatch.setattr(copilot, "COPILOT_BACKUP_PATH", tmp_path / "copilot.backup")

        monkeypatch.setattr(pi, "PI_CONFIG_PATH", tmp_path / "pi-models.json")
        monkeypatch.setattr(pi, "PI_BACKUP_PATH", tmp_path / "pi-models.backup.json")

        return codex_dir / "ucode.config.toml"


# ---------------------------------------------------------------------------
# Agent launch tests — one test per (agent, model)
# ---------------------------------------------------------------------------
#
# Each test:
#   1. Writes the agent config for the specific model
#   2. Runs the binary with the validate_cmd prompt
#   3. Asserts exit code 0 and non-empty stdout
#
# Tests are skipped when the binary is not installed or no models are available.
# ---------------------------------------------------------------------------

# Model exclusions live here so a temporary outage can be scoped consistently
# across every harness that exercises the affected model.
E2E_MODEL_SKIP_HARNESSES: dict[str, frozenset[str]] = {
    # Codex nano is unreliably slow and exceeds the E2E timeout.
    "gpt-5-4-nano": frozenset({"codex"}),
    # The CI OpenAI project cannot serve this snapshot in its geography.
    "gpt-5-3-codex": frozenset({"codex", "pi"}),
    # Bedrock Grok rejects request/tool shapes from these harnesses.
    "grok": frozenset({"codex", "copilot", "pi"}),
    # gpt-oss rejects Codex's `parallel_tool_calls` on the Responses API.
    "gpt-oss": frozenset({"codex"}),
    # These Gemini endpoints hang OpenCode well past its E2E timeout.
    "gemini-3-1-flash-lite": frozenset({"opencode"}),
    "gemini-3-7-flash": frozenset({"opencode"}),
    # Image-only Gemini endpoints reject function calling, which Pi's launch smoke requires.
    "flash-lite-image": frozenset({"pi"}),
    # These endpoints do not support Copilot's MLflow chat route.
    "-codex": frozenset({"copilot"}),
    "gpt-5-5": frozenset({"copilot"}),
    # Copilot's chat-completions route cannot combine reasoning with function tools for these
    # models. Pi also fails against the Luna and Sol variants.
    "gpt-5-6-luna": frozenset({"copilot", "pi"}),
    "gpt-5-6-sol": frozenset({"copilot", "pi"}),
    "gpt-5-6-terra": frozenset({"copilot"}),
    "gpt-6-luna": frozenset({"pi"}),
    "gpt-6-sol": frozenset({"pi"}),
}


def _model_is_skipped(model: str, harness: str) -> bool:
    normalized = model.lower()
    return any(
        fragment in normalized and harness in harnesses
        for fragment, harnesses in E2E_MODEL_SKIP_HARNESSES.items()
    )


def _require_binary(binary: str):
    if not shutil.which(binary):
        pytest.skip(f"`{binary}` is not installed")


# ---------------------------------------------------------------------------
# Per-model parametrization
# ---------------------------------------------------------------------------
# The live catalog is shared by every PR, so one misbehaving model must fail only its own case.
# Each ``*_per_model`` launch test is parametrized over its catalog at collection time via
# ``pytest_generate_tests``; ``e2e_state_for`` caches the fetch so the fixture reuses it.


@dataclasses.dataclass(frozen=True)
class _CatalogFetchError:
    """Placeholder case for a catalog that could not be fetched; the test body fails with it."""

    message: str


def _codex_launch_models(state: dict) -> list[str]:
    return [m for m in (state.get("codex_models") or []) if not _model_is_skipped(m, "codex")]


def _claude_launch_models(state: dict) -> list[tuple[str, str]]:
    return _launchable_model_items(state.get("claude_models") or {})


def _gemini_launch_models(state: dict) -> list[str]:
    models: list = state.get("gemini_models") or []
    # Image-only models can't serve Gemini CLI's tool calls.
    if os.name == "nt":
        models = [m for m in models if not m.endswith("-image")]
    return models


def _opencode_launch_models(state: dict) -> list[tuple[str, str]]:
    return TestOpencodeLaunch()._all_models(state)


def _copilot_launch_models(state: dict) -> list[tuple[str, str]]:
    from ucode.agents import copilot

    # Models Copilot has no wire API for are left out of the catalog, as the launch always did.
    return [
        (family, model)
        for family, model in TestCopilotLaunch()._all_models(state)
        if copilot.build_copilot_catalog([model])
    ]


def _pi_launch_models(state: dict) -> list[tuple[str, str]]:
    return TestPiLaunch()._all_models(state)


# test function name -> (catalog -> model cases, "No ..." message when the catalog is empty)
_PER_MODEL_CASES = {
    "test_launch_codex_per_model": (_codex_launch_models, "No Codex models available"),
    "test_launch_claude_per_model": (
        _claude_launch_models,
        "No launchable Claude models available",
    ),
    "test_launch_gemini_per_model": (_gemini_launch_models, "No Gemini models available"),
    "test_launch_opencode_per_model": (_opencode_launch_models, "No OpenCode models available"),
    "test_launch_copilot_per_model": (
        _copilot_launch_models,
        "No Copilot-compatible models available",
    ),
    "test_launch_pi_per_model": (_pi_launch_models, "No Pi-compatible models available"),
}


def _case_id(case) -> str:
    return "-".join(case) if isinstance(case, tuple) else case


def _per_model_params(lister, empty_message: str) -> list:
    workspace = _ws()
    if not workspace:
        return [
            pytest.param(
                None,
                id="no-workspace",
                marks=pytest.mark.skip(
                    reason="Set UCODE_TEST_WORKSPACE=https://... to run E2E tests"
                ),
            )
        ]
    try:
        cases = lister(e2e_state_for(workspace))
    except Exception as exc:  # an auth/catalog outage must stay red, not vanish at collection
        error = _CatalogFetchError(f"{type(exc).__name__}: {exc}")
        return [pytest.param(error, id="catalog-fetch-error")]
    if not cases:
        return [pytest.param(None, id="no-models", marks=pytest.mark.skip(reason=empty_message))]
    return [pytest.param(case, id=_case_id(case)) for case in cases]


def pytest_generate_tests(metafunc):
    entry = _PER_MODEL_CASES.get(metafunc.function.__name__)
    if entry is not None and "model_case" in metafunc.fixturenames:
        metafunc.parametrize("model_case", _per_model_params(*entry))


class TestCodexLaunch:
    """Run codex against every available codex model."""

    @pytest.mark.skipif(sys.platform != "win32", reason="Windows ProgramData config.toml check")
    def test_windows_programdata_config_toml_loaded_by_codex(self):
        """Verify Windows Codex reads ``%ProgramData%\\OpenAI\\Codex\\config.toml`` with no user config."""
        from ucode.managed_files import windows_codex_system_config_path

        _require_binary("codex")
        cfg_path = windows_codex_system_config_path()
        assert not cfg_path.exists(), f"{cfg_path} must not exist before the test"
        config_dir = _codex_home_outside_tmp() / ".codex"
        config_dir.mkdir(parents=True)
        cfg_path.parent.mkdir(parents=True, exist_ok=True)
        try:
            cfg_path.write_text(
                '[mcp_servers.ug-system-config-probe]\nurl = "https://example.invalid/mcp"\n',
                encoding="utf-8",
            )
            result = _run_agent(
                ["codex", "mcp", "list"],
                env={**os.environ, "CODEX_HOME": str(config_dir)},
                timeout=60,
            )
        finally:
            cfg_path.unlink(missing_ok=True)
        assert result.returncode == 0, f"stdout={result.stdout!r} stderr={result.stderr!r}"
        lines = [ln for ln in result.stdout.splitlines() if "ug-system-config-probe" in ln]
        assert lines and any("enabled" in ln.lower() for ln in lines), result.stdout


class TestClaudeLaunch:
    """Run claude against every available claude model (sonnet, opus, haiku)."""


# The gateway accepts MINIMAL for these models and rejects it for 3.6 Flash (PR #2133),
# so both the Gemini CLI and OpenCode caps share the set.
_GEMINI_MINIMAL_MODELS = frozenset(
    {"system.ai.gemini-3-5-flash", "system.ai.gemini-3-1-flash-lite"}
)


def _configure_gemini_minimal_thinking(settings_path: Path) -> None:
    """Append LOW/MINIMAL thinking overrides to the Gemini CLI's test settings."""
    settings = json.loads(settings_path.read_text(encoding="utf-8"))
    overrides = settings.setdefault("modelConfigs", {}).setdefault("customOverrides", [])
    for match, level in (
        ({"overrideScope": "core"}, "LOW"),
        *(({"model": model}, "MINIMAL") for model in sorted(_GEMINI_MINIMAL_MODELS, reverse=True)),
    ):
        overrides.append(
            {
                "match": match,
                "modelConfig": {
                    "generateContentConfig": {"thinkingConfig": {"thinkingLevel": level}}
                },
            }
        )
    settings_path.write_text(json.dumps(settings), encoding="utf-8")


def _configure_opencode_minimal_thinking(config_path: Path) -> None:
    """Set the lowest thinking level for every managed OpenCode model in its config.

    Gemini gets ``thinkingLevel`` (MINIMAL only where the gateway accepts it). The
    ``databricks-anthropic`` and ``databricks-oss`` providers (the Anthropic Messages
    provider for Claude, and the OpenAI-compatible Responses provider for GPT and
    open-weight models) get no thinking field: captured default requests show OpenCode
    sends no thinking there, which is already the lowest level, and some Claude models
    reject budget thinking outright — so OpenCode's defaults stay in place.
    """
    config = json.loads(config_path.read_text(encoding="utf-8"))
    providers = config.get("provider", {})
    for model_id, entry in providers.get("databricks-google", {}).get("models", {}).items():
        if model_id.lower().endswith("-image"):
            continue
        thinking = entry.setdefault("options", {}).setdefault("thinkingConfig", {})
        thinking["thinkingLevel"] = "minimal" if model_id in _GEMINI_MINIMAL_MODELS else "low"
    config_path.write_text(json.dumps(config), encoding="utf-8")


class TestGeminiLaunch:
    """Run the real Gemini CLI against every available gemini model."""


class TestGeminiFreshInstall:
    """Verify Gemini works from ucode env without writing user settings.json."""


class TestOpencodeLaunch:
    """Run OpenCode against the available native and OSS model providers."""

    def _all_models(self, e2e_state: dict) -> list[tuple[str, str]]:
        """Return [(provider, model_id), ...] for all opencode models."""
        opencode_models: dict = e2e_state.get("opencode_models") or {}
        out: list[tuple[str, str]] = []
        for provider, models in opencode_models.items():
            for model in models or []:
                if _model_is_skipped(model, "opencode"):
                    continue
                out.append((provider, model))
        return out


class TestCopilotLaunch:
    """Run Copilot on every catalog model through one session registry.

    Gemini is excluded by design — Databricks' Gemini translator rejects the
    `stream_options` field Copilot CLI sends. Other incompatible models are
    scoped to Copilot in E2E_MODEL_SKIP_HARNESSES.
    """

    def _all_models(self, e2e_state: dict) -> list[tuple[str, str]]:
        """Return [(family, model_id), ...] for every model copilot can talk to."""
        out: list[tuple[str, str]] = []
        claude_models: dict = e2e_state.get("claude_models") or {}
        for family, model_id in _launchable_model_items(claude_models):
            out.append((f"claude-{family}", model_id))
        for model in e2e_state.get("codex_models") or []:
            if _model_is_skipped(model, "copilot"):
                continue
            out.append(("codex", model))
        return out

    def test_incompatible_models_are_skipped(self):
        state = {
            "codex_models": [
                "databricks-gpt-5-6-luna",
                "databricks-gpt-5-6-sol",
                "databricks-gpt-5-6-terra",
                "databricks-gpt-6-astra",
                "databricks-gpt-6-luna",
                "databricks-gpt-6-sol",
                "databricks-gpt-6-1-sol",
                "databricks-gpt-5-4",
                "databricks-gpt-5-6",
            ]
        }
        assert self._all_models(state) == [
            ("codex", "databricks-gpt-6-astra"),
            ("codex", "databricks-gpt-6-luna"),
            ("codex", "databricks-gpt-6-sol"),
            ("codex", "databricks-gpt-6-1-sol"),
            ("codex", "databricks-gpt-5-4"),
            ("codex", "databricks-gpt-5-6"),
        ]


class TestPiLaunch:
    """Run pi against every available model across all four providers.

    Pi has dedicated providers per family (claude, codex, gemini, oss); this
    test exercises each one end-to-end through the validation path.
    """

    def _all_models(self, e2e_state: dict) -> list[tuple[str, str]]:
        out: list[tuple[str, str]] = []
        claude_models: dict = e2e_state.get("claude_models") or {}
        for family, model_id in _launchable_model_items(claude_models):
            out.append((f"claude-{family}", model_id))
        for model in e2e_state.get("codex_models") or []:
            if not _model_is_skipped(model, "pi"):
                out.append(("codex", model))
        for model in e2e_state.get("gemini_models") or []:
            if not _model_is_skipped(model, "pi"):
                out.append(("gemini", model))
        return out

    def test_incompatible_models_are_skipped(self):
        state = {
            "codex_models": [
                "databricks-gpt-5-6-luna",
                "databricks-gpt-5-6-sol",
                "databricks-gpt-6-luna",
                "databricks-gpt-6-sol",
                "databricks-gpt-5-4",
            ]
        }
        assert self._all_models(state) == [("codex", "databricks-gpt-5-4")]


# ---------------------------------------------------------------------------
# Web search MCP — Databricks-backed Responses API
# ---------------------------------------------------------------------------
#
# Verifies the web_search MCP path against a real workspace:
#   1. The Responses API call with tools=[{type: web_search}] returns text.
#   2. The MCP server subprocess answers initialize/tools/list and tools/call
#      correctly when DATABRICKS_HOST and UCODE_WEB_SEARCH_MODEL are set.
#
# Skipped when the workspace has no Responses-API endpoint (codex_models
# empty), since web_search is unavailable in that case by design.
# ---------------------------------------------------------------------------


def _first_codex_model(e2e_state: dict) -> str:
    models = [
        model
        for model in (e2e_state.get("codex_models") or [])
        if not _model_is_skipped(model, "web_search")
    ]
    if not models:
        pytest.skip("No Responses-API (codex) models available on this workspace")
    return models[0]


def test_web_search_supports_astra():
    state = {"codex_models": ["databricks-gpt-6-astra", "databricks-gpt-5-4"]}
    assert _first_codex_model(state) == "databricks-gpt-6-astra"


class TestWebSearchMcpSubprocess:
    """Drive the `ucode mcp web-search` subprocess over stdio and assert the
    full MCP protocol works end-to-end with a real workspace."""

    def test_subprocess_initialize_list_and_call(self, e2e_state, e2e_workspace):
        if not shutil.which("ucode"):
            pytest.skip("`ucode` binary is not on PATH")
        model = _first_codex_model(e2e_state)

        env = {
            **os.environ,
            "DATABRICKS_HOST": e2e_workspace,
            "UCODE_WEB_SEARCH_MODEL": model,
        }
        # Three MCP requests, one per line.
        requests = [
            '{"jsonrpc":"2.0","id":1,"method":"initialize","params":{}}',
            '{"jsonrpc":"2.0","id":2,"method":"tools/list"}',
            (
                '{"jsonrpc":"2.0","id":3,"method":"tools/call",'
                '"params":{"name":"web_search","arguments":'
                '{"query":"latest anthropic announcement"}}}'
            ),
        ]
        proc = subprocess_cross_os.run(
            ["ucode", "mcp", "web-search"],
            input="\n".join(requests) + "\n",
            capture_output=True,
            text=True,
            env=env,
            timeout=120,
        )
        assert proc.returncode == 0, (
            f"ucode mcp web-search exited {proc.returncode}; stderr={proc.stderr[:500]!r}"
        )

        import json as _json

        responses = [_json.loads(line) for line in proc.stdout.strip().splitlines()]
        assert len(responses) == 3, f"Expected 3 responses, got {len(responses)}: {responses}"

        init = responses[0]["result"]
        assert init["serverInfo"]["name"] == "ucode-web-search"

        tools = responses[1]["result"]["tools"]
        assert any(t["name"] == "web_search" for t in tools)

        call_result = responses[2]["result"]
        assert "isError" not in call_result, (
            f"web_search tool call returned an error: {call_result['content'][0]['text'][:300]}"
        )
        text = call_result["content"][0]["text"]
        assert isinstance(text, str) and text.strip(), "tool call returned empty text"


# ---------------------------------------------------------------------------
# Auth recovery tests
# ---------------------------------------------------------------------------
#
# These tests verify that when Databricks auth fails (empty token), the agents
# recover by re-authenticating rather than hanging or crashing.
#
# Claude uses apiKeyHelper (shell command called by Claude Code on each refresh).
# Gemini/OpenCode/Copilot use get_databricks_token() at launch and on refresh.
# ---------------------------------------------------------------------------


def _run_gemini_gateway_smoke(workspace: str, model: str, token: str) -> str:
    """Call the Gemini gateway directly with a text-only prompt.

    This keeps auth recovery coverage focused on the recovered Databricks token
    instead of Gemini CLI's separate tool-calling request shape.
    """
    url = f"{build_tool_base_url('gemini', workspace)}/v1beta/models/{model}:generateContent"
    payload = {
        "contents": [
            {"role": "user", "parts": [{"text": "say hi in 5 words or less"}]},
        ],
    }
    headers = {
        "Authorization": f"Bearer {token}",
        "Content-Type": "application/json",
        "Accept": "application/json",
    }
    tags = request_tags_header_value(os.environ)
    if tags:
        headers[AI_GATEWAY_REQUEST_TAGS_HEADER] = tags
    case_id = json.loads(tags or "{}").get("ug_ci_case", "unavailable")
    context = f"model={model} ug_ci_case={case_id}"
    req = urllib_request.Request(
        url,
        data=json.dumps(payload).encode("utf-8"),
        headers=headers,
        method="POST",
    )
    timeout_seconds = 30
    try:
        with urllib_request.urlopen(req, timeout=timeout_seconds) as response:
            body = response.read().decode("utf-8")
    except urllib_error.HTTPError as exc:
        body = exc.read().decode("utf-8", errors="replace") if exc.fp else ""
        raise AssertionError(
            f"Gemini gateway smoke failed: {context} HTTP {exc.code}: {body[:500]}"
        ) from exc
    except (TimeoutError, urllib_error.URLError) as exc:
        if isinstance(exc, urllib_error.URLError) and not isinstance(exc.reason, TimeoutError):
            raise
        # Matches the e2e shards' `--only-rerun 'timed out after [0-9]+s'`, so a slow live
        # model gets the same single rerun as the CLI launch tests.
        raise AssertionError(
            f"Gemini gateway smoke for {context} timed out after {timeout_seconds}s"
        ) from exc

    data = json.loads(body)
    return data.get("candidates", [{}])[0].get("content", {}).get("parts", [{}])[0].get("text", "")


class TestGeminiAuthRecovery:
    """Gemini uses get_databricks_token() at launch — verify it reauths and
    recovers when the first token fetch returns empty."""

    def test_recovers_when_initial_token_empty(
        self, tmp_path, monkeypatch, e2e_state, e2e_workspace, e2e_token
    ):
        import ucode.config_io as config_io_mod
        from ucode.agents import gemini

        _require_binary("gemini")
        gemini_models: list = e2e_state.get("gemini_models") or []
        if not gemini_models:
            pytest.skip("No Gemini models available on this workspace")

        monkeypatch.setattr(config_io_mod, "APP_DIR", tmp_path)
        monkeypatch.setattr(gemini, "GEMINI_ENV_PATH", tmp_path / "ucode.env")
        monkeypatch.setattr(gemini, "GEMINI_BACKUP_PATH", tmp_path / "gemini-ucode-env.backup")
        monkeypatch.setattr(gemini, "GEMINI_HOME_DIR", tmp_path / ".gemini-home")
        monkeypatch.setattr(
            gemini, "GEMINI_SETTINGS_PATH", tmp_path / ".gemini-home" / ".gemini" / "settings.json"
        )

        model = gemini_models[0]
        fake_db_dir = _make_reauth_fake_databricks(tmp_path / "fake_db", e2e_token)

        with pytest.MonkeyPatch().context() as mp:
            mp.setattr("ucode.state.save_state", lambda s: None)
            mp.setenv("PATH", f"{fake_db_dir}{os.pathsep}{os.environ['PATH']}")
            # get_databricks_token will fail first, reauth, then return e2e_token
            _, recovered_token = gemini.write_tool_config(
                {**e2e_state, "workspace": e2e_workspace}, model
            )

        assert recovered_token == e2e_token, (
            "Expected recovered token after reauth, got empty. "
            "get_databricks_token may not be retrying after auth login."
        )

        assert _run_gemini_gateway_smoke(e2e_workspace, model, recovered_token).strip()


def _make_reauth_fake_databricks(tmp_path, real_token: str) -> str:
    """Write a fake `databricks` binary that returns empty on the first `auth token`
    call, then returns a real token on subsequent calls (simulating session expiry
    followed by successful re-auth). Returns the directory containing the binary."""
    tmp_path.mkdir(parents=True, exist_ok=True)
    call_count = tmp_path / "db_calls"
    call_count.write_text("0")
    script = tmp_path / "fake_databricks.py"
    script.write_text(
        "import json, sys\n"
        "from pathlib import Path\n"
        f"calls = Path({str(call_count)!r})\n"
        "count = int(calls.read_text())\n"
        "calls.write_text(str(count + 1))\n"
        # auth login is a silent no-op (re-auth succeeds immediately)
        "if 'auth login' in ' '.join(sys.argv[1:]):\n"
        "    sys.exit(0)\n"
        # first auth token call returns empty (simulates expired session)
        f"token = '' if count == 0 else {real_token!r}\n"
        "print(json.dumps({'access_token': token, 'token_type': 'Bearer'}))\n"
    )
    # Windows finds the `.cmd` shim through PATHEXT; POSIX needs an executable `databricks`.
    if os.name == "nt":
        (tmp_path / "databricks.cmd").write_text(f'@"{sys.executable}" "{script}" %*\r\n')
    else:
        fake = tmp_path / "databricks"
        fake.write_text(f'#!/bin/sh\nexec "{sys.executable}" "{script}" "$@"\n')
        fake.chmod(0o755)
    return str(tmp_path)
