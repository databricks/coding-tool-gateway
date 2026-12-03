"""Transient rate limits must not silently bypass a subagent's routing decision."""

import io
import json
import urllib.error
from contextlib import nullcontext
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from tests.conftest import metric_observations
from ucode import databricks, metrics
from ucode.smart_routing import routing

WORKSPACE = "https://example.databricks.com"
MODEL = "system.ai.gpt-6-luna"


@pytest.fixture
def clock(monkeypatch):
    clock = SimpleNamespace(now=100.0, sleeps=[])

    def sleep(delay):
        clock.sleeps.append(delay)
        clock.now += delay

    monkeypatch.setattr(routing.time, "monotonic", lambda: clock.now)
    monkeypatch.setattr(routing.time, "sleep", sleep)
    monkeypatch.setattr(databricks.random, "uniform", lambda *_: 0)
    return clock


def error(status=429, retry_after="2"):
    return urllib.error.HTTPError(
        WORKSPACE + routing.ROUTING_PATH,
        status,
        "gateway failure",
        {"Retry-After": retry_after},
        io.BytesIO(b'{"error_code":"REQUEST_LIMIT_EXCEEDED"}'),
    )


def select(*, timeout=30):
    return routing.select_route(
        WORKSPACE,
        "token",
        "Read the input file",
        [(MODEL, "codex")],
        router_name="stable",
        timeout=timeout,
    )


@pytest.mark.parametrize("rate_limits", [2, 4, 7])
def test_rate_limit_recovery_preserves_request_and_records_each_attempt(
    monkeypatch, clock, metrics_recorder, rate_limits
):
    response = SimpleNamespace(
        status=200,
        read=lambda: json.dumps({"route_selection": [{"route_option": {"model": MODEL}}]}).encode(),
    )
    errors = [error() for _ in range(rate_limits)]
    transport = Mock(side_effect=[*errors, nullcontext(response)])
    monkeypatch.setattr(routing.urllib.request, "urlopen", transport)

    decision, reason = select()

    assert reason is None and decision.model == MODEL
    assert clock.sleeps == [2] * rate_limits
    assert all(exc.fp.closed for exc in errors)
    calls = transport.call_args_list
    assert all(call.args[0] is calls[0].args[0] for call in calls)
    assert [call.kwargs["timeout"] for call in calls] == [
        30 - 2 * attempt for attempt in range(rate_limits + 1)
    ]
    attempts = metric_observations(metrics_recorder, metrics.HTTP_REQUEST_DURATION_MS)
    assert [(labels["attempt"], labels["http_status_code"]) for _, labels in attempts] == [
        *((attempt + 1, 429) for attempt in range(rate_limits)),
        (rate_limits + 1, 200),
    ]
    assert (
        sum(count for count, _ in metric_observations(metrics_recorder, metrics.HTTP_RETRY_COUNT))
        == rate_limits
    )
    assert all(
        workspace == WORKSPACE and labels["api_operation"] == "routes_select"
        for workspace, name, _, labels in metrics_recorder.pending
        if name in {metrics.HTTP_RETRY_COUNT, metrics.HTTP_REQUEST_DURATION_MS}
    )


def test_persistent_rate_limit_falls_back_after_eight_attempts(monkeypatch, clock):
    transport = Mock(side_effect=[error() for _ in range(8)])
    monkeypatch.setattr(routing.urllib.request, "urlopen", transport)

    decision, reason = select()

    assert decision is None and "HTTP 429" in reason
    assert transport.call_count == 8
    assert clock.sleeps == [2] * 7


@pytest.mark.parametrize("status", [400, 401, 403, 500, 503])
def test_other_http_errors_are_not_retried(monkeypatch, clock, status):
    transport = Mock(side_effect=error(status))
    monkeypatch.setattr(routing.urllib.request, "urlopen", transport)

    decision, reason = select()

    assert decision is None and f"HTTP {status}" in reason
    assert transport.call_count == 1 and clock.sleeps == []


def test_backoff_cannot_extend_the_routing_budget(monkeypatch, clock):
    transport = Mock(side_effect=error(retry_after="5"))
    monkeypatch.setattr(routing.urllib.request, "urlopen", transport)

    decision, reason = select(timeout=1)

    assert decision is None and "HTTP 429" in reason
    assert transport.call_count == 1 and clock.sleeps == []


def test_persistent_rate_limit_stops_when_default_backoff_would_outlive_budget(monkeypatch, clock):
    transport = Mock(side_effect=[error(retry_after=None) for _ in range(8)])
    monkeypatch.setattr(routing.urllib.request, "urlopen", transport)

    decision, reason = select(timeout=10)

    assert decision is None and "HTTP 429" in reason
    assert clock.sleeps == [1, 2, 4]
    assert [call.kwargs["timeout"] for call in transport.call_args_list] == [10, 9, 7, 3]


def test_no_request_is_sent_if_scheduling_consumes_remaining_budget(monkeypatch, clock):
    def sleep(delay):
        clock.now += 30

    monkeypatch.setattr(routing.time, "sleep", sleep)
    transport = Mock(side_effect=error())
    monkeypatch.setattr(routing.urllib.request, "urlopen", transport)

    decision, reason = select()

    assert decision is None and "timed out" in reason
    assert transport.call_count == 1
