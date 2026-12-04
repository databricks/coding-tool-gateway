"""Local usage reports use the existing pricer without changing routing or snapshots."""

import hashlib
import json
from decimal import Decimal

import pytest
from typer.testing import CliRunner

from ucode.cli import app
from ucode.smart_routing import codex_savings, pricing, session_env, session_log
from ucode.smart_routing.usage import render_usage


@pytest.fixture
def recorded(tmp_path, monkeypatch):
    monkeypatch.setattr(session_log, "LOG_DIR", tmp_path / "logs")
    usage = tmp_path / "usage.json"
    usage.write_text(
        json.dumps(
            {
                "version": 2,
                "session_id": "session-one",
                "entries": [
                    {
                        "agent": "child",
                        "routed": True,
                        "served": "cheap",
                        "baseline": "expensive",
                        "usage": {"input_tokens": 1_000_000},
                    }
                ],
            }
        )
    )
    cache = tmp_path / "prices.json"
    pricing.write_price_cache(
        cache,
        {
            "cheap": pricing.ModelPrice(input=Decimal("1")),
            "expensive": pricing.ModelPrice(input=Decimal("5")),
        },
    )
    return usage, cache


@pytest.mark.parametrize("harness", ["claude", "codex"])
def test_usage_costs_and_read_only_behavior(recorded, harness):
    usage, cache = recorded
    before = usage.read_bytes(), cache.read_bytes()
    result = CliRunner().invoke(
        app,
        [
            "smart-router-usage",
            "--harness",
            harness,
            "--session",
            "session-one",
            "--usage",
            str(usage),
            "--price-cache",
            str(cache),
        ],
    )
    assert result.exit_code == 0, result.output
    for value in ("$4.00 (80%)", "$1.00", "$5.00"):
        assert value in result.output
    assert before == (usage.read_bytes(), cache.read_bytes())


@pytest.mark.parametrize(
    ("update", "reason"),
    [
        ({"pending_steps": 2}, "pending"),
        ({"incomplete_usage": True}, "incomplete"),
        ({"session_id": "another-session"}, "different session"),
        ({"entries": []}, "No recorded usage"),
        ({"version": 99}, "invalid"),
    ],
)
def test_unavailable_is_not_zero_savings(recorded, update, reason):
    usage, cache = recorded
    document = json.loads(usage.read_text())
    document.update(update)
    usage.write_text(json.dumps(document))
    output = render_usage("claude", "session-one", usage_path=usage, price_cache=cache)
    assert "Savings unavailable:" in output
    assert reason in output
    assert "Estimated savings:" not in output
    if update == {"entries": []}:
        assert "history is unavailable" not in output


def test_missing_rates_and_snapshot(recorded):
    usage, cache = recorded
    cache.unlink()
    assert "rates are missing" in render_usage(
        "claude", "session-one", usage_path=usage, price_cache=cache
    )
    usage.unlink()
    assert "No persisted usage" in render_usage("claude", "session-one", usage_path=usage)


def test_cost_increase(recorded):
    usage, cache = recorded
    document = json.loads(usage.read_text())
    document["entries"][0].update(served="expensive", baseline="cheap")
    usage.write_text(json.dumps(document))
    output = render_usage("codex", "session-one", usage_path=usage, price_cache=cache)
    assert "Estimated cost increase: $4.00 (400%)" in output


def test_codex_uses_launch_config_and_session_hash(recorded, monkeypatch, tmp_path):
    usage, cache = recorded
    controls = tmp_path / "env.json"
    monkeypatch.setenv(session_env.SESSION_ENV_VAR, str(controls))
    codex_savings.config_path(controls).write_text(
        json.dumps({"usage_directory": str(tmp_path), "price_cache": str(cache)})
    )
    target = tmp_path / (hashlib.sha256(b"session-one").hexdigest() + ".json")
    usage.rename(target)
    assert "$4.00 (80%)" in render_usage("codex", "session-one")
    assert "No persisted usage" in render_usage("codex", "other-session")


def test_no_collection_configuration(monkeypatch):
    monkeypatch.delenv(session_env.SESSION_ENV_VAR, raising=False)
    assert "not configured" in render_usage("codex", "session-one")


def test_usage_dir_is_claude_only(recorded):
    usage, cache = recorded
    result = CliRunner().invoke(
        app,
        [
            "smart-router-usage",
            "--harness",
            "codex",
            "--session",
            "session-one",
            "--usage-dir",
            str(usage.parent),
            "--price-cache",
            str(cache),
        ],
    )
    assert result.exit_code != 0
    assert "Claude-specific" in result.output


def test_codex_pending_command_prices_completed_turns_only(recorded):
    usage, cache = recorded
    document = json.loads(usage.read_text())
    document["pending_steps"] = 1
    usage.write_text(json.dumps(document))
    output = render_usage("codex", "session-one", usage_path=usage, price_cache=cache)
    assert "completed turns only" in output
    assert "excludes the current usage request" in output
    assert "$4.00 (80%)" in output
    # The footer pricer must retain its stricter, whole-session completeness contract.
    from ucode.smart_routing import savings

    assert savings.usage_savings(usage, price_cache=cache, baseline_session_start=False) is None
    document["incomplete_usage"] = True
    usage.write_text(json.dumps(document))
    assert "Estimated savings:" not in render_usage(
        "codex", "session-one", usage_path=usage, price_cache=cache
    )


def test_per_request_table_preserves_distinct_requests_and_shared_time_format(recorded):
    import time

    usage, cache = recorded
    document = json.loads(usage.read_text())
    entry = document["entries"][0]
    at = time.time() - 125
    document.update(
        request_history_complete=True,
        requests=[
            {"at": at, "duration_ms": 1234, "entry": entry},
            {"at": at, "entry": {**entry, "baseline": "cheap", "routed": False}},
        ],
    )
    usage.write_text(json.dumps(document))
    output = render_usage("claude", "session-one", usage_path=usage, price_cache=cache)
    assert output.index("Estimated savings:") < output.index("WHEN")
    rows = [
        line
        for line in output.splitlines()
        if line.startswith(session_log.format_age(at, time.time()))
    ]
    assert len(rows) == 2
    assert all("$1.00" in row and "cheap" in row for row in rows)
    assert "$5.00" in rows[0] and "$4.00" in rows[0]
    assert "$0.00" in rows[1]
    assert "TIME" not in output
    assert "Details" not in output
    assert "1.2s" not in output


def test_legacy_snapshots_do_not_invent_request_history(recorded):
    usage, cache = recorded
    output = render_usage("claude", "session-one", usage_path=usage, price_cache=cache)
    assert "Per-request history is unavailable" in output
    assert "Estimated savings:" in output


def test_zero_token_row_keeps_recorded_baseline(recorded):
    usage, cache = recorded
    document = json.loads(usage.read_text())
    entry = {
        "agent": "main",
        "served": "cheap",
        "baseline": "expensive",
        "usage": {"input_tokens": 0},
    }
    document.update(request_history_complete=True, requests=[{"entry": entry}])
    usage.write_text(json.dumps(document))
    output = render_usage("claude", "session-one", usage_path=usage, price_cache=cache)
    rows = [line for line in output.splitlines() if "$0.00" in line]
    assert len(rows) == 1
    assert "cheap" in rows[0] and "expensive" in rows[0]


def test_unchanged_models_still_report_actual_cost_and_zero_savings(recorded):
    usage, cache = recorded
    document = json.loads(usage.read_text())
    document["entries"][0]["baseline"] = "cheap"
    usage.write_text(json.dumps(document))
    output = render_usage("codex", "session-one", usage_path=usage, price_cache=cache)
    assert "Estimated savings: $0.00 (0%)" in output
    assert "Actual estimated cost: $1.00" in output
    assert "Baseline estimated cost: $1.00" in output


def test_invalid_or_mismatched_snapshot_never_shows_request_costs(recorded):
    usage, cache = recorded
    document = json.loads(usage.read_text())
    document.update(
        session_id="another-session",
        requests=[{"entry": document["entries"][0]}],
    )
    usage.write_text(json.dumps(document))
    output = render_usage("claude", "session-one", usage_path=usage, price_cache=cache)
    assert "different session" in output
    assert "WOULD COST" not in output
    usage.write_text("[]")
    assert "invalid" in render_usage("claude", "session-one", usage_path=usage, price_cache=cache)


def test_request_and_summary_reject_invalid_attribution(recorded):
    usage, cache = recorded
    document = json.loads(usage.read_text())
    document["entries"][0]["routed"] = None
    document["requests"] = [{"entry": document["entries"][0]}]
    document["request_history_complete"] = True
    usage.write_text(json.dumps(document))
    output = render_usage("claude", "session-one", usage_path=usage, price_cache=cache)
    assert "Savings unavailable:" in output
    assert "$1.00" not in output and "$5.00" not in output


def test_request_cost_increase_uses_leading_minus(recorded):
    usage, cache = recorded
    document = json.loads(usage.read_text())
    document["entries"][0].update(served="expensive", baseline="cheap")
    document["requests"] = [{"entry": document["entries"][0]}]
    document["request_history_complete"] = True
    usage.write_text(json.dumps(document))
    output = render_usage("claude", "session-one", usage_path=usage, price_cache=cache)
    assert "-$4.00" in output
    assert "$-4.00" not in output


def test_usage_directory_resolves_encoded_session_and_spaced_paths(tmp_path):
    directory = tmp_path / "usage data"
    directory.mkdir()
    (directory / "session%2F%C3%A9.json").write_text(
        json.dumps(
            {
                "version": 2,
                "session_id": "session/é",
                "entries": [
                    {
                        "agent": "child",
                        "routed": True,
                        "served": "cheap",
                        "baseline": "expensive",
                        "usage": {"input_tokens": 1_000_000},
                    }
                ],
            }
        )
    )
    cache = tmp_path / "prices data.json"
    pricing.write_price_cache(
        cache,
        {
            "cheap": pricing.ModelPrice(input=Decimal("1")),
            "expensive": pricing.ModelPrice(input=Decimal("5")),
        },
    )
    result = CliRunner().invoke(
        app,
        [
            "smart-router-usage",
            "--harness",
            "claude",
            "--session",
            "session/é",
            "--usage-dir",
            str(directory),
            "--price-cache",
            str(cache),
        ],
    )
    assert result.exit_code == 0, result.output
    assert "$4.00 (80%)" in result.output
