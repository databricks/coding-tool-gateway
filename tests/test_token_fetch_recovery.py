"""Recovered authentication errors remain distinct from terminal failures."""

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


def test_uncaught_token_oserror_remains_terminal(metrics_recorder, missing_token, monkeypatch):
    databricks.clear_databricks_token_cache()
    monkeypatch.setattr(databricks, "databricks_cli_path", lambda: "/unavailable/databricks")

    def unavailable_cli(*args, **kwargs):
        raise OSError("CLI unavailable")

    monkeypatch.setattr(databricks, "run", unavailable_cli)
    with pytest.raises(OSError) as raised:
        cli._live_status_managed_state(missing_token, None)
    metrics.failure(metrics.COMMAND_OPERATION, raised.value)
    [(_, error)] = metric_observations(metrics_recorder, metrics.UG_CLI_ERROR)
    assert error["operation"] == metrics.DATABRICKS_TOKEN_FETCH_OPERATION
    assert error["error_code"] == "network_error"
    assert error["continued_with_fallback"] is False
