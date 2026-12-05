"""Offline checks for the CUJ 5 spend seed's guard, target and request cap."""

import socket
import urllib.error
from decimal import Decimal

import pytest

from scripts import seed_cuj5_spend as seed

TIER = Decimal("0.01")
BELOW = {
    "current_spend": "0",
    "effective_threshold": "10",
    "recommended_agent": "CODING_AGENT_CLAUDE_CODE",
    "recommended_model": seed.SONNET_MODEL,
}


def _sender(output_tokens):
    calls = []

    def send():
        calls.append(1)
        return {"usage": {"input_tokens": 20, "output_tokens": output_tokens}}

    return send, calls


def test_above_tier_recommendation_needs_no_seed():
    assert seed.above_tier({"recommended_agent": seed.CODEX, "recommended_model": seed.LUNA_MODEL})
    assert not seed.above_tier(BELOW)


def test_target_covers_the_gap_with_margin():
    assert seed.spend_target(BELOW, TIER) == Decimal("0.15")
    assert seed.spend_target({**BELOW, "current_spend": "0.2"}, TIER) == 0
    assert seed.spend_target({"effective_threshold": "10"}, TIER) == Decimal("0.15")


def test_missing_threshold_falls_back_to_budget_status_then_bootstrap():
    fresh = {"recommended_agent": "CODING_AGENT_CLAUDE_CODE"}
    filled = seed.with_budget_status(fresh, {"threshold": "20", "spend": "0.05"})
    assert seed.spend_target(filled, TIER) == Decimal("0.225")
    assert seed.with_budget_status(fresh, None) == fresh
    assert seed.spend_target(fresh, TIER) == seed.BOOTSTRAP_TARGET


def test_seed_stops_at_the_target():
    send, calls = _sender(512)
    sent, spent = seed.seed(send, Decimal("0.015"))
    assert sent == len(calls) == 2
    assert spent >= Decimal("0.015")


def test_seed_sends_nothing_for_a_zero_target():
    send, calls = _sender(512)
    assert seed.seed(send, Decimal("0")) == (0, Decimal("0"))
    assert not calls


def test_seed_never_exceeds_the_request_cap():
    send, calls = _sender(0)
    sent, _ = seed.seed(send, Decimal("100"))
    assert sent == len(calls) == seed.MAX_REQUESTS


def test_token_mint_retries_dns_then_succeeds(monkeypatch):
    calls = []

    def request(method, path, **kwargs):
        calls.append(path)
        if len(calls) == 1:
            raise urllib.error.URLError(socket.gaierror(socket.EAI_NONAME, "lookup failed"))
        return {"access_token": "seed-token"}

    monkeypatch.setattr(seed, "_request", request)
    monkeypatch.setattr("time.sleep", lambda seconds: None)
    assert seed._token("client", "secret") == "seed-token"
    assert calls == ["/oidc/v1/token"] * 2


def test_token_mint_does_not_retry_http_rejection(monkeypatch):
    calls = []

    def request(method, path, **kwargs):
        calls.append(path)
        raise urllib.error.HTTPError("https://seed.example", 403, "denied", {}, None)

    monkeypatch.setattr(seed, "_request", request)
    with pytest.raises(urllib.error.HTTPError):
        seed._token("client", "secret")
    assert calls == ["/oidc/v1/token"]
