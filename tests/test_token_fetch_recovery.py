from concurrent.futures import ThreadPoolExecutor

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
        (metrics.DATABRICKS_TOKEN_FETCH_OPERATION, True),
        (metrics.DATABRICKS_TOKEN_FETCH_OPERATION, False),
    ]
    assert all(e["error_code"] == "authentication_failed" for e in errors)
    assert (
        len(metric_observations(metrics_recorder, metrics.DATABRICKS_TOKEN_FETCH_DURATION_MS)) == 2
    )


def test_recovered_exception_can_later_fail_terminally(metrics_recorder):
    error = RuntimeError("invalid token")
    with metrics.recovering(metrics.DATABRICKS_TOKEN_FETCH_OPERATION, RuntimeError):
        metrics.failure(metrics.DATABRICKS_TOKEN_FETCH_OPERATION, error)
        wrapped = RuntimeError("wrapped")
        wrapped.__cause__ = error
        metrics.failure(metrics.DATABRICKS_TOKEN_FETCH_OPERATION, wrapped)
    metrics.failure(metrics.DATABRICKS_TOKEN_FETCH_OPERATION, wrapped)
    metrics.failure(metrics.COMMAND_OPERATION, wrapped)
    errors = [attrs for _, attrs in metric_observations(metrics_recorder, metrics.UG_CLI_ERROR)]
    assert [e["continued_with_fallback"] for e in errors] == [True, False]


def test_recovery_scope_is_operation_and_context_local(metrics_recorder):
    operation = metrics.DATABRICKS_TOKEN_FETCH_OPERATION
    with metrics.recovering(operation, RuntimeError):
        with metrics.recovering(metrics.MODELS_LIST_OPERATION, RuntimeError):
            metrics.failure(operation, RuntimeError("invalid token"))
        metrics.failure(metrics.MODELS_LIST_OPERATION, RuntimeError("HTTP 503"))
        with ThreadPoolExecutor(max_workers=1) as pool:
            pool.submit(metrics.failure, operation, RuntimeError("invalid token")).result()
        with pytest.raises(ValueError):
            with metrics.recovering(metrics.MODELS_LIST_OPERATION, RuntimeError):
                raise ValueError("scope exits")
        metrics.failure(metrics.MODELS_LIST_OPERATION, RuntimeError("HTTP 503"))
    metrics.failure(operation, RuntimeError("invalid token"))
    errors = [attrs for _, attrs in metric_observations(metrics_recorder, metrics.UG_CLI_ERROR)]
    assert [e["continued_with_fallback"] for e in errors] == [True, False, False, False, False]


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
    assert error["operation"] == metrics.DATABRICKS_TOKEN_FETCH_OPERATION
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
    assert error["operation"] == metrics.DATABRICKS_TOKEN_FETCH_OPERATION
    assert error["error_code"] == "authentication_failed"
    assert error["continued_with_fallback"] is True
    assert (
        len(metric_observations(metrics_recorder, metrics.DATABRICKS_TOKEN_FETCH_DURATION_MS)) == 1
    )
