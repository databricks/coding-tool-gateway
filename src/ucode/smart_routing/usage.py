"""Read-only session savings summary and per-request cost comparisons."""

from __future__ import annotations

import hashlib
import json
import time
from decimal import Decimal
from pathlib import Path

from ucode.constants import AGENT_CODEX
from ucode.smart_routing import codex_savings, pricing, savings, session_log
from ucode.smart_routing.session_env import session_env_path


def _money(amount: Decimal) -> str:
    if 0 < abs(amount) < Decimal("0.000001"):
        return "<$0.000001" if amount > 0 else "-<$0.000001"
    places = 6 if 0 < abs(amount) < Decimal("0.01") else 2
    return f"${amount:,.{places}f}"


def _request_table(document: dict, price_cache: Path | None) -> list[str]:
    requests = document.get("requests")
    if not document:
        return []
    if not isinstance(requests, list) or not requests:
        return ["Per-request history is unavailable for this snapshot; older totals are preserved."]
    prices = pricing.read_price_cache(price_cache) if price_cache is not None else None
    rows = []
    now = time.time()
    for request in requests:
        if not isinstance(request, dict) or not isinstance(request.get("entry"), dict):
            continue
        entry = request["entry"]
        served, baseline = entry.get("served"), entry.get("baseline")
        if entry.get("agent") != "main" and entry.get("routed") is False:
            baseline = served
        costs = None
        usage = entry.get("usage")
        if (
            prices
            and document.get("incomplete_usage") is not True
            and savings._valid_token_usage(usage)
            and isinstance(served, str)
            and isinstance(baseline, str)
        ):
            tokens = pricing.TokenUsage.from_message_usage(
                usage, uncovered_writes_1h=not savings.uses_base_cache_writes(served)
            )
            costs = savings._response_costs(
                prices, pricing.model_key(served), pricing.model_key(baseline), tokens
            )
        rows.append(
            (
                session_log._age(request.get("at"), now),
                session_log._short_model(served),
                session_log._short_model(baseline),
                _money(costs[1]) if costs else "—",
                _money(costs[0]) if costs else "—",
                _money(costs[1] - costs[0]) if costs else "—",
            )
        )
    headers = ("WHEN", "MODEL", "BASELINE", "WOULD COST", "ACTUAL", "SAVED")
    widths = [max(map(len, column)) for column in zip(headers, *rows, strict=True)]
    lines = ["Requests (completed responses; newest last)", ""]
    lines.extend(
        "  ".join(cell.ljust(width) for cell, width in zip(row, widths, strict=True)).rstrip()
        for row in (headers, *rows)
    )
    lines.append("When = response completed, as in routing logs; — = unavailable.")
    if document.get("request_history_complete") is not True:
        lines.append(
            "Older usage has no per-request history; the summary includes those retained totals."
        )
    return lines


def render_usage(
    harness: str,
    session: str,
    *,
    usage_path: Path | None = None,
    price_cache: Path | None = None,
) -> str:
    """Describe the persisted snapshot, including why an estimate cannot be shown."""
    scope = []
    reason = None
    summary = []
    document = {}
    if harness == AGENT_CODEX and usage_path is None:
        try:
            config = json.loads(codex_savings.config_path(session_env_path()).read_text())
            usage_path = Path(config["usage_directory"]) / (
                hashlib.sha256(session.encode()).hexdigest() + ".json"
            )
            price_cache = Path(config["price_cache"])
        except (OSError, ValueError, KeyError, TypeError, RuntimeError):
            reason = "Savings collection is not configured for this launch."
    if usage_path is None:
        reason = reason or "Savings collection is not configured for this launch."
    else:
        try:
            document = json.loads(usage_path.read_text(encoding="utf-8"))
            entries, pending = savings._snapshot_fields(document)
            if document.get("session_id") != session:
                reason = "Snapshot belongs to a different session."
                document = {}
            elif document.get("incomplete_usage") is True:
                reason = "Usage is incomplete; missing usage or attribution prevents an estimate."
            elif pending is None:
                reason = "Pending usage metadata is invalid."
            elif pending != 0 and harness != AGENT_CODEX:
                reason = "Usage is pending; wait for the current work to finish."
            elif not entries:
                reason = "No recorded usage yet."
            elif price_cache is None:
                reason = "No launch price cache is configured."
            elif pricing.read_price_cache(price_cache) is None:
                reason = (
                    "Model rates are missing, expired, or invalid in this launch's price cache."
                )
            else:
                if harness == AGENT_CODEX and pending:
                    # Codex merges usage into entries only after the owning turn completes.
                    scope.append(
                        "Scope: completed turns only; excludes the current usage request and "
                        "all other pending turns."
                    )
                computed = savings._price_usage_entries(
                    document, entries, price_cache=price_cache, require_change=False
                )
                if computed is None:
                    reason = "Usage, baseline attribution, or model rates are missing or invalid."
                else:
                    saved, baseline, expires = computed
                    if expires <= time.time():
                        reason = "Price rates expired."
                    else:
                        segment = savings.savings_segment(saved, baseline)
                        label = (
                            "Estimated savings" if segment["saved"] else "Estimated cost increase"
                        )
                        summary.extend(
                            [
                                f"{label}: {segment['amount']} ({segment['percent']})",
                                f"Actual estimated cost: {_money(baseline - saved)}",
                                f"Baseline estimated cost: {_money(baseline)}",
                            ]
                        )
        except FileNotFoundError:
            reason = "No persisted usage snapshot yet."
        except (OSError, ValueError, TypeError, OverflowError):
            reason = "Usage snapshot is unreadable or invalid."
            document = {}
    if reason:
        summary.append(f"Savings unavailable: {reason}")
    return "\n".join(
        [
            "Smart Router savings",
            "",
            *summary,
            *scope,
            "",
            *_request_table(document, price_cache),
        ]
    )
