"""Read-only session savings summary and per-request cost comparisons."""

from __future__ import annotations

import json
import math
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
    return f"{'-' if amount < 0 else ''}${abs(amount):,.{places}f}"


def _request_table(document: dict, price_cache: Path | None) -> list[str]:
    requests = document.get("requests")
    if not document:
        return []
    if not isinstance(requests, list) or not requests:
        if document.get("entries"):
            return [
                "Per-request history is unavailable for this snapshot; older totals are preserved."
            ]
        return []
    prices = pricing.read_price_cache_with_expiry(price_cache) if price_cache is not None else None
    rows = []
    now = time.time()
    ordered = sorted(
        requests,
        key=lambda r: (
            r.get("at")
            if isinstance(r, dict) and type(r.get("at")) in (int, float)
            else float("inf")
        ),
    )
    for request in ordered:
        if not isinstance(request, dict) or not isinstance(request.get("entry"), dict):
            continue
        entry = request["entry"]
        costs = (
            savings.price_usage_entry(document, entry, prices)
            if prices and document.get("incomplete_usage") is not True
            else None
        )
        rows.append(
            (
                session_log.format_age(request.get("at"), now),
                session_log.format_model(entry.get("served")),
                session_log.format_model(costs.baseline_model if costs else entry.get("baseline")),
                _money(costs.baseline_cost) if costs else "—",
                _money(costs.actual) if costs else "—",
                _money(costs.baseline_cost - costs.actual) if costs else "—",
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
            "Some older requests are not shown; the summary includes their retained totals."
        )
    return lines


def _codex_scope(session: str, usage_path: Path) -> bool | None:
    """Return whether the live collector can account for this session, if known."""
    try:
        controls = session_env_path()
        config = json.loads(codex_savings.config_path(controls).read_text())
        if (
            codex_savings.usage_file_path(Path(config["usage_directory"]), session).resolve()
            != usage_path.resolve()
        ):
            return None
        status = json.loads(codex_savings.footer_path(controls).read_text())
        if not isinstance(status, dict):
            return None
        expires = status.get("scope_expires_at")
        if (
            status.get("scope_thread_id") != session
            or type(status.get("scope_current")) is not bool
            or type(expires) not in (int, float)
            or not math.isfinite(expires)
            or expires <= time.time()
        ):
            return None
        return status["scope_current"]
    except (OSError, ValueError, KeyError, TypeError, RuntimeError, OverflowError):
        return None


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
            usage_path = codex_savings.usage_file_path(Path(config["usage_directory"]), session)
            price_cache = Path(config["price_cache"])
        except (OSError, ValueError, KeyError, TypeError, RuntimeError):
            reason = "Savings collection is not configured for this launch."
    if usage_path is None:
        reason = "Savings collection is not configured for this launch."
    else:
        try:
            document = json.loads(usage_path.read_text(encoding="utf-8"))
            entries, pending = savings.snapshot_fields(document)
            if document.get("session_id") != session:
                reason = "Snapshot belongs to a different session."
                document = {}
            elif document.get("incomplete_usage") is True:
                reason = "Usage is incomplete; missing usage or attribution prevents an estimate."
            elif pending is None:
                reason = "Pending usage metadata is invalid."
                document = {}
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
                computed = savings.price_usage_entries(
                    document, entries, price_cache=price_cache, require_change=False
                )
                if computed is None:
                    reason = "Usage, baseline attribution, or model rates are missing or invalid."
                else:
                    if computed.expires_at <= time.time():
                        reason = "Price rates expired."
                    else:
                        segment = savings.savings_segment(computed.saved, computed.baseline)
                        label = (
                            "Estimated savings" if segment["saved"] else "Estimated cost increase"
                        )
                        summary.extend(
                            [
                                f"{label}: {segment['amount']} ({segment['percent']})",
                                f"Actual estimated cost: {_money(computed.baseline - computed.saved)}",
                                f"Baseline estimated cost: {_money(computed.baseline)}",
                            ]
                        )
        except FileNotFoundError:
            reason = "No persisted usage snapshot yet."
        except (OSError, ValueError, TypeError, OverflowError):
            reason = "Usage snapshot is unreadable or invalid."
            document = {}
    if harness == AGENT_CODEX and document.get("session_id") == session:
        current = _codex_scope(session, usage_path) if usage_path is not None else None
        if current is False:
            scope.append(
                "Scope: historical persisted usage; work after a cold resume is not included."
            )
        elif current is None:
            scope.append(
                "Scope cannot be verified; persisted usage may exclude work after a cold resume."
            )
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
