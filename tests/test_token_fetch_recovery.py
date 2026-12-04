import pytest

from tests.conftest import metric_observations
from ucode import cli, databricks, metrics, skills_download, skills_state
from ucode.skills_state import SkillInstall

HOST = "https://dbc-test.cloud.databricks.com"
PROFILE = "token-recovery"


@pytest.fixture
def missing_token(monkeypatch):
    monkeypatch.delenv("DATABRICKS_BEARER", raising=False)
    monkeypatch.delenv("DATABRICKS_BEARER_COMMAND", raising=False)
    monkeypatch.setattr(databricks, "_log_auth_diagnostics", lambda: None)
    databricks._remember_token_failure(
        (HOST, PROFILE), "No cached token. Run databricks auth login."
    )
    return {"workspace": HOST, "profile": PROFILE}


@pytest.mark.parametrize("caller", ["budget", "skills"])
def test_recovered_token_memo_remains_terminal_when_required(
    metrics_recorder, missing_token, tmp_path, caller
):
    if caller == "budget":
        managed = {"smart_defaults": {"tiers": [{"model": "default"}]}}
        assert cli._fetch_budget_recommendation(missing_token, managed) is None
        assert cli._fetch_budget_recommendation(missing_token, managed) is None
    else:
        skill_dir = tmp_path / "triage"
        skill_dir.mkdir()
        (skill_dir / "SKILL.md").write_text("skill")
        skills_state.record_downloads(
            [
                SkillInstall(
                    fqn="main.default.triage",
                    bundle_name="triage",
                    workspace=HOST,
                    scope="user",
                    base=str(tmp_path),
                    dirs=[str(skill_dir)],
                    uc_update_time="2026-01-01T00:00:00Z",
                )
            ]
        )
        skills_download.refresh_downloaded_skills_on_launch(missing_token)
        assert skills_state.list_downloaded()[0]["fqn"] == "main.default.triage"

    with pytest.raises(databricks.DatabricksLoginRequiredError) as raised:
        databricks.get_databricks_token(HOST, PROFILE)
    metrics.failure(metrics.COMMAND_OPERATION, raised.value)

    errors = [attrs for _, attrs in metric_observations(metrics_recorder, metrics.UG_CLI_ERROR)]
    assert [(e["operation"], e["continued_with_fallback"]) for e in errors] == [
        *[(metrics.DATABRICKS_TOKEN_FETCH_OPERATION, True)] * (2 if caller == "budget" else 1),
        (str(metrics_recorder.common.get("command", metrics.COMMAND_OPERATION)), False),
    ]
    assert all(e["error_code"] == "authentication_failed" for e in errors)
    assert len(
        metric_observations(metrics_recorder, metrics.DATABRICKS_TOKEN_FETCH_DURATION_MS)
    ) == (3 if caller == "budget" else 2)


@pytest.mark.parametrize("caller", ["budget", "live_models", "live_managed"])
def test_token_oserror_matches_caller_recovery(metrics_recorder, monkeypatch, caller):
    state = {"workspace": HOST, "profile": PROFILE}
    monkeypatch.delenv("DATABRICKS_BEARER", raising=False)
    monkeypatch.delenv("DATABRICKS_BEARER_COMMAND", raising=False)
    monkeypatch.setattr(databricks, "_log_auth_diagnostics", lambda: None)
    monkeypatch.setattr(databricks, "databricks_cli_path", lambda: "/unavailable/databricks")
    unavailable = OSError("CLI unavailable")

    def unavailable_cli(*args, **kwargs):
        raise unavailable

    monkeypatch.setattr(databricks, "run", unavailable_cli)
    if caller == "budget":
        managed = {"smart_defaults": {"tiers": [{"model": "default"}]}}
        assert cli._fetch_budget_recommendation(state, managed) is None
    else:
        with pytest.raises(OSError) as raised:
            if caller == "live_models":
                cli._live_status_model_state(state, {"claude"})
            else:
                cli._live_status_managed_state(state, None)
        assert raised.value is unavailable
        metrics.failure(metrics.COMMAND_OPERATION, raised.value)
    [(_, error)] = metric_observations(metrics_recorder, metrics.UG_CLI_ERROR)
    assert error["operation"] == (
        metrics.DATABRICKS_TOKEN_FETCH_OPERATION
        if caller == "budget"
        else str(metrics_recorder.common.get("command", metrics.COMMAND_OPERATION))
    )
    assert error["error_code"] == "network_error"
    assert error["continued_with_fallback"] is (caller == "budget")


@pytest.mark.parametrize(
    "caller", ["router_hook", "managed_skills", "cowork_hook", "gemini_refresh"]
)
def test_indirect_token_failures_recover(
    metrics_recorder, missing_token, tmp_path, monkeypatch, caller
):
    from ucode import state
    from ucode.agents import gemini
    from ucode.agents.desktop import cowork_routing

    state.save_state(missing_token)
    monkeypatch.delenv("OAUTH_TOKEN", raising=False)
    monkeypatch.setattr(databricks, "databricks_cli_path", lambda: "/unavailable/databricks")

    def expired_credentials(args, **kwargs):
        import subprocess

        return subprocess.CompletedProcess(args, 1, stdout="", stderr="invalid_grant")

    monkeypatch.setattr(databricks, "run", expired_credentials)
    if caller == "router_hook":
        assert cli._router_hook_token(HOST, PROFILE, False) is None
    elif caller == "managed_skills":
        assert (
            cli._configure_managed_skills({"skills": {"names": ["main.default.triage"]}}) is False
        )
    elif caller == "cowork_hook":
        import json

        config = tmp_path / "cowork.json"
        config.write_text(
            json.dumps({"version": 1, "workspace": HOST, "profile": PROFILE, "use_pat": False})
        )
        monkeypatch.setattr(cowork_routing, "active_gateway_profile", lambda *args: {})
        monkeypatch.setattr(cowork_routing, "_enabled", lambda *args: True)
        assert cowork_routing.run_hook({"hook_event_name": "SessionStart"}, config, HOST) == {}
    else:
        from unittest.mock import Mock

        stop = Mock()
        stop.wait.side_effect = [False, True]
        gemini._refresh_forever({**missing_token, "gemini_models": ["gemini-test"]}, stop)

    [(_, error)] = metric_observations(metrics_recorder, metrics.UG_CLI_ERROR)
    assert error["operation"] == str(
        metrics_recorder.common.get("command", metrics.COMMAND_OPERATION)
    )
    assert error["error_code"] == "authentication_failed"
    assert error["continued_with_fallback"] is True
    assert (
        len(metric_observations(metrics_recorder, metrics.DATABRICKS_TOKEN_FETCH_DURATION_MS)) == 1
    )


def test_recommendation_failure_is_not_reported_as_token_failure(metrics_recorder, monkeypatch):
    monkeypatch.setattr(cli, "get_databricks_token", lambda *args: "token")

    def unavailable(*args):
        raise RuntimeError("recommendation unavailable")

    monkeypatch.setattr(cli, "get_model_recommendation", unavailable)
    managed = {"smart_defaults": {"tiers": [{"model": "default"}]}}
    assert cli._fetch_budget_recommendation({"workspace": HOST}, managed) is None
    assert metric_observations(metrics_recorder, metrics.UG_CLI_ERROR) == []


def test_auth_token_command_reports_terminal_failure(metrics_recorder, missing_token, monkeypatch):
    from typer.testing import CliRunner

    monkeypatch.setattr(cli, "load_state", lambda: missing_token)
    result = CliRunner().invoke(cli.app, ["auth-token"])
    assert result.exit_code == 1
    [(_, error)] = metric_observations(metrics_recorder, metrics.UG_CLI_ERROR)
    assert error["operation"] == "auth-token"
    assert error["error_code"] == "authentication_failed"
    assert error["continued_with_fallback"] is False


def test_gemini_non_token_refresh_failure_is_a_command_fallback(metrics_recorder, monkeypatch):
    from unittest.mock import Mock

    from ucode.agents import gemini

    stop = Mock()
    stop.wait.side_effect = [False, True]
    gemini._refresh_forever({"workspace": HOST}, stop)
    [(_, error)] = metric_observations(metrics_recorder, metrics.UG_CLI_ERROR)
    assert error["operation"] == str(
        metrics_recorder.common.get("command", metrics.COMMAND_OPERATION)
    )
    assert error["continued_with_fallback"] is True
    assert error["error_code"] == "operation_failed"


def test_cli_failure_recovers_then_auth_token_fails(metrics_recorder, monkeypatch):
    import subprocess

    from typer.testing import CliRunner

    state = {"workspace": HOST, "profile": PROFILE}
    monkeypatch.delenv("DATABRICKS_BEARER", raising=False)
    monkeypatch.delenv("DATABRICKS_BEARER_COMMAND", raising=False)
    monkeypatch.setattr(databricks, "_log_auth_diagnostics", lambda: None)
    monkeypatch.setattr(databricks, "databricks_cli_path", lambda: "/unavailable/databricks")
    monkeypatch.setattr(databricks, "_auth_login_supports_no_browser", lambda cli: False)
    monkeypatch.setattr(
        databricks,
        "run",
        lambda args, **kwargs: subprocess.CompletedProcess(args, 1, "", "invalid_grant"),
    )
    monkeypatch.setattr(cli, "load_state", lambda: state)
    managed = {"smart_defaults": {"tiers": [{"model": "default"}]}}
    assert cli._fetch_budget_recommendation(state, managed) is None
    result = CliRunner().invoke(cli.app, ["auth-token"])
    assert result.exit_code == 1
    errors = [attrs for _, attrs in metric_observations(metrics_recorder, metrics.UG_CLI_ERROR)]
    assert [(e["operation"], e["continued_with_fallback"]) for e in errors] == [
        (metrics.DATABRICKS_TOKEN_FETCH_OPERATION, True),
        ("auth-token", False),
    ]
    assert all(e["error_code"] == "authentication_failed" for e in errors)


def test_cowork_warmup_recovers_token_failure(metrics_recorder, missing_token, monkeypatch):
    from ucode.agents.desktop import cowork_hooks

    monkeypatch.setattr(cowork_hooks, "_probe_all", lambda *args: pytest.fail("unexpected probe"))
    assert (
        cowork_hooks._warm(
            {"server": "https://example.com"}, HOST, PROFILE, use_pat=False, timeout=1
        )
        == {}
    )
    [(_, error)] = metric_observations(metrics_recorder, metrics.UG_CLI_ERROR)
    assert (error["operation"], error["continued_with_fallback"]) == (
        metrics.DATABRICKS_TOKEN_FETCH_OPERATION,
        True,
    )
    assert error["error_code"] == "authentication_failed"
    assert (
        len(metric_observations(metrics_recorder, metrics.DATABRICKS_TOKEN_FETCH_DURATION_MS)) == 1
    )


def test_web_search_token_failure_is_terminal_for_tool(
    metrics_recorder, missing_token, monkeypatch
):
    from ucode import mcp_web_search

    monkeypatch.setenv("DATABRICKS_HOST", HOST)
    monkeypatch.setenv("DATABRICKS_CONFIG_PROFILE", PROFILE)
    monkeypatch.setenv("UCODE_WEB_SEARCH_MODEL", "test-model")
    result = mcp_web_search._handle_tools_call({"query": "hello"})
    assert result["isError"] is True
    assert "Failed to acquire Databricks token" in result["content"][0]["text"]
    [(_, error)] = metric_observations(metrics_recorder, metrics.UG_CLI_ERROR)
    assert (error["operation"], error["continued_with_fallback"]) == (
        metrics.DATABRICKS_TOKEN_FETCH_OPERATION,
        False,
    )
    assert error["error_code"] == "authentication_failed"


def test_native_mcp_cli_token_failure_recovers(metrics_recorder, missing_token):
    from tests.test_published_agent_config import _manifest, _raw_config
    from ucode import published_agent_config

    manifest = _manifest(
        _raw_config(
            codex_config={
                "codex": {
                    "requirements": {
                        "mcp_servers": {"admin": {"identity": {"url": "https://a.example.com"}}}
                    }
                }
            }
        )
    )
    manifest["mcp_servers"] = {"server_list": ["system.ai.ug"]}
    requirements, _ = published_agent_config._compose_codex_native(
        {
            **missing_token,
            "codex_native_config_manifest": manifest,
        }
    )
    assert "admin" in requirements["mcp_servers"]
    [(_, error)] = metric_observations(metrics_recorder, metrics.UG_CLI_ERROR)
    assert (error["operation"], error["continued_with_fallback"]) == (
        metrics.DATABRICKS_TOKEN_FETCH_OPERATION,
        True,
    )
    assert error["error_code"] == "authentication_failed"
