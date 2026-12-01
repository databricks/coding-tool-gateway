"""Keep CUJ 5's shared service principal above its budget tier.

CUJ 5's above-tier tests expect `recommendModel` to return Codex/Luna for `UG_CUJ_SP_CLIENT_ID`,
which needs that principal's monthly spend on the CUJ 5 budget at or above the tier. Budgets reset
monthly and nothing else spends as this principal on the CUJ 5 workspace, so without this seed
CUJ 5 fails from the 1st of every month. The guard skips inference once the tier is reached.
"""

import argparse
import json
import os
import sys
import urllib.parse
import urllib.request
from decimal import Decimal

HOST = "https://dbc-497adeef-62c0.cloud.databricks.com"
BUDGET_ID = "25c4ce5c-fcd6-4d00-8266-69030cc1a236"
CODEX = "CODING_AGENT_CODEX"
LUNA_MODEL = "system.ai.gpt-5-6-luna"
SONNET_MODEL = "system.ai.claude-sonnet-4-6"
# Hard cap on spend per run: at most MAX_REQUESTS * MAX_TOKENS output tokens (about $0.31).
MAX_REQUESTS = 40
MAX_TOKENS = 512
# Estimate only, at Sonnet list prices in USD per token; the budget's own figure arrives later.
INPUT_PRICE = Decimal("3") / 1_000_000
OUTPUT_PRICE = Decimal("15") / 1_000_000
# Overshoot the gap because the estimate can undercount what the budget records.
SAFETY_FACTOR = Decimal("1.5")
PROMPT = "Write a detailed, multi-paragraph history of lighthouses."


def _request(method, path, token=None, body=None, form=None, headers=None):
    headers = {"content-type": "application/json", **(headers or {})}
    data = None
    if token:
        headers["authorization"] = f"Bearer {token}"
    if form is not None:
        headers["content-type"] = "application/x-www-form-urlencoded"
        data = urllib.parse.urlencode(form).encode()
    elif body is not None:
        data = json.dumps(body).encode()
    request = urllib.request.Request(HOST + path, data=data, headers=headers, method=method)
    with urllib.request.urlopen(request, timeout=60) as response:
        return json.load(response)


def _token(client_id, client_secret):
    form = {
        "grant_type": "client_credentials",
        "scope": "all-apis",
        "client_id": client_id,
        "client_secret": client_secret,
    }
    token = _request("POST", "/oidc/v1/token", form=form)["access_token"]
    if os.environ.get("GITHUB_ACTIONS") == "true":
        print(f"::add-mask::{token}")
    return token


def _tier_percentage(token):
    configs = _request("GET", "/api/ai-gateway/v2/coding-agent-configs", token)
    smart_defaults = configs["coding_agent_configs"][0]["smart_defaults"]
    assert smart_defaults["budget_id"] == BUDGET_ID, smart_defaults
    tiers = [
        tier
        for tier in smart_defaults["tiers"]
        if tier["recommended_agent"] == CODEX and tier["recommended_model"] == LUNA_MODEL
    ]
    assert len(tiers) == 1, smart_defaults
    return Decimal(str(tiers[0]["spending_percentage"]))


def _recommendation(token):
    return _request("POST", "/api/ai-gateway/v2/coding-agent-configs:recommendModel", token, {})


def above_tier(recommendation):
    return (
        recommendation.get("recommended_agent") == CODEX
        and recommendation.get("recommended_model") == LUNA_MODEL
    )


def spend_gap(recommendation, tier_percentage):
    """Dollars still needed to reach the tier; a fresh principal may omit its spend."""
    threshold = Decimal(str(recommendation["effective_threshold"]))
    spend = Decimal(str(recommendation.get("current_spend") or 0))
    return max(threshold * tier_percentage - spend, Decimal("0"))


def estimated_cost(usage):
    return (
        usage.get("input_tokens", 0) * INPUT_PRICE + usage.get("output_tokens", 0) * OUTPUT_PRICE
    )


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--dry-run", action="store_true", help="report the status without sending inference"
    )
    args = parser.parse_args()
    client_id = os.environ.get("UG_CUJ_SP_CLIENT_ID")
    client_secret = os.environ.get("UG_CUJ_SP_CLIENT_SECRET")
    if not client_id or not client_secret:
        print("::error::UG_CUJ_SP_CLIENT_ID and UG_CUJ_SP_CLIENT_SECRET are required")
        return 1

    token = _token(client_id, client_secret)
    tier_percentage = _tier_percentage(token)
    before = _recommendation(token)
    print(f"Before: {json.dumps(before)}")
    if above_tier(before):
        print("Already at or above the tier; sending no inference.")
        return 0
    target = spend_gap(before, tier_percentage) * SAFETY_FACTOR
    print(f"Estimated spend needed: ${target:.4f} (tier {tier_percentage:%})")
    if args.dry_run:
        return 0

    body = {
        "model": SONNET_MODEL,
        "max_tokens": MAX_TOKENS,
        "messages": [{"role": "user", "content": PROMPT}],
    }
    spent = Decimal("0")
    sent = 0
    while sent < MAX_REQUESTS and spent < target:
        response = _request(
            "POST",
            "/ai-gateway/anthropic/v1/messages",
            token,
            body,
            headers={"anthropic-version": "2023-06-01"},
        )
        sent += 1
        spent += estimated_cost(response.get("usage", {}))
    print(f"Sent {sent} requests, estimated ${spent:.4f}")
    if spent < target:
        print(f"::warning::Hit the {MAX_REQUESTS}-request cap below the estimated target")
    # Spend reaches the budget with a delay of up to a few hours, so this may not move yet.
    print(f"After: {json.dumps(_recommendation(token))}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
