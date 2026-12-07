"""Price coding-agent token sums into a smart-routing savings estimate.

Each routed child's tokens are compared with the main model selected when it ran.
Unrouted children add their actual cost to both totals, without a routing saving.
First-prompt routing uses the pre-routing main model for main and routed-child work
until a manual model switch. Unknown usage or child attribution hides the estimate.

The mod persists cumulative usage after each turn. Keep imports lightweight because
it runs this module in a fresh process to price each snapshot.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
import time
from dataclasses import dataclass
from decimal import ROUND_HALF_UP, Decimal
from itertools import chain
from pathlib import Path

from ucode.constants import AGENT_CLAUDE, ENABLE_SMART_ROUTING_SAVINGS_ENV_VAR
from ucode.smart_routing.pricing import (
    ModelPrice,
    TokenUsage,
    model_key,
    read_price_cache_with_expiry,
    token_cost,
    workspace_digest,
)

MODULE = "ucode.smart_routing.savings"
USAGE_FILENAME = "savings-usage.json"
_USAGE_VERSION = 2
_USAGE_RETENTION_SECONDS = 30 * 24 * 3600
_CENT = Decimal("0.01")


def usage_directory(app_dir: Path, workspace: str, *, agent: str = AGENT_CLAUDE) -> Path:
    """Durable native-session snapshots for one fully selected workspace."""
    return app_dir / f"{agent}-savings" / workspace_digest(workspace)


def _write_usage(path: Path, document: dict) -> None:
    from ucode.config_io import atomic_write_json
    from ucode.os_compatibility.file_lock_cross_os import (
        acquire_exclusive_file_lock,
        release_file_lock,
    )

    path.parent.mkdir(parents=True, exist_ok=True)
    # Serialize expiry with saves so cleanup cannot delete another session's fresh snapshot.
    with (path.parent / ".usage.lock").open("a") as lock:
        acquire_exclusive_file_lock(lock, timeout=5)
        try:
            atomic_write_json(path, document)
            cutoff = time.time() - _USAGE_RETENTION_SECONDS
            for previous in chain(path.parent.glob("*.json"), path.parent.glob(".*.json.*.tmp")):
                try:
                    if (
                        previous != path
                        and not previous.is_symlink()
                        and previous.is_file()
                        and previous.stat().st_mtime < cutoff
                    ):
                        previous.unlink()
                except OSError:
                    # Retention failure must not discard the snapshot just saved.
                    pass
        finally:
            release_file_lock(lock)


def _valid_token_usage(usage: object) -> bool:
    if not isinstance(usage, dict):
        return False

    def counts(source: dict, keys: tuple[str, ...]) -> bool:
        return all(
            key not in source or (type(source[key]) is int and source[key] >= 0) for key in keys
        )

    token_keys = (
        "input_tokens",
        "output_tokens",
        "cache_creation_input_tokens",
        "cache_read_input_tokens",
    )
    if not counts(usage, token_keys):
        return False
    has_counts = any(key in usage for key in token_keys)
    if "cache_creation" not in usage:
        return has_counts
    split = usage["cache_creation"]
    split_keys = ("ephemeral_5m_input_tokens", "ephemeral_1h_input_tokens")
    return (
        isinstance(split, dict)
        and counts(split, split_keys)
        and (has_counts or any(key in split for key in split_keys))
        and (
            "cache_creation_input_tokens" not in usage
            or sum(split.get(key, 0) for key in split_keys) <= usage["cache_creation_input_tokens"]
        )
    )


def uses_base_cache_writes(model: str, *, native_responses: bool = False) -> bool:
    """Recognize hosted GPT Responses models, including verified Claude aliases."""
    if native_responses:
        original = f"system.ai.{model_key(model)}"
    else:
        prefix = "anthropic-aigw-"
        if not model.startswith(prefix):
            return False
        checksum, _, original = model.removesuffix("[1m]")[len(prefix) :].partition("-")
        if checksum != hashlib.sha256(original.encode("utf-8")).hexdigest()[:8]:
            return False
    return original in {
        "system.ai.gpt-5-6-luna",
        "system.ai.gpt-5-6-sol",
        "system.ai.gpt-5-6-terra",
        "system.ai.gpt-6-astra",
        "system.ai.gpt-6-luna",
        "system.ai.gpt-6-sol",
        "system.ai.gpt-6-1-sol",
        "system.ai.gpt-6-1-terra",
    }


def pricer_argv(*, python: str, price_cache: Path, baseline_session_start: bool) -> list[str]:
    """The command the Claude mod runs (plus ``--usage PATH``) to price its token sums."""
    # -P keeps the launch directory off sys.path, so a project file can't shadow a stdlib module.
    argv = [python, "-P", "-m", MODULE, "--price-cache", str(price_cache)]
    if baseline_session_start:
        argv.append("--baseline-session-start")
    return argv


def _response_costs(
    prices: dict[str, ModelPrice], served_key: str, baseline_key: str, tokens: TokenUsage
) -> tuple[Decimal, Decimal] | None:
    """``(actual, baseline)`` dollars for one entry, or None when either model can't be priced."""
    served_price = prices.get(served_key)
    baseline_price = prices.get(baseline_key)
    if served_price is None or baseline_price is None:
        return None
    actual = token_cost(served_price, tokens)
    baseline = token_cost(baseline_price, tokens)
    if actual is None or baseline is None:
        return None
    return actual, baseline


def snapshot_fields(document: object) -> tuple[list, int | None]:
    if (
        not isinstance(document, dict)
        or type(document.get("version")) is not int
        or document["version"] not in (1, _USAGE_VERSION)
        or not isinstance(document.get("entries"), list)
    ):
        raise ValueError("unsupported savings usage snapshot")
    pending = document.get("pending_steps", 0)
    return document["entries"], pending if type(pending) is int and pending >= 0 else None


def usage_savings(
    usage_path: Path, *, price_cache: Path, baseline_session_start: bool
) -> tuple[Decimal, Decimal, float] | None:
    """The ``(saved, baseline, expires_at)`` estimate, or None with nothing to claim.

    Dollar totals expire at the earliest Unix expiry time of the rates they use.

    None until routing changed some model, and whenever an entry is malformed, baseline-less or
    unpriced: an undercounted figure would be worse than none. A file that can't be read as the
    mod's format at all is an error, not an empty estimate.
    """
    # The launch flag still tells the mod which baseline to capture for new requests.
    # It cannot reinterpret a saved request after a preset change.
    _ = baseline_session_start
    result = _read_usage_price(usage_path, price_cache=price_cache)
    return (result.saved, result.baseline, result.expires_at) if result else None


def _read_usage_price(usage_path: Path, *, price_cache: Path) -> UsagePrice | None:
    document = json.loads(usage_path.read_text(encoding="utf-8"))
    entries, pending = snapshot_fields(document)
    if document.get("incomplete_usage") is True or pending != 0:
        return None
    return price_usage_entries(document, entries, price_cache=price_cache)


@dataclass(frozen=True)
class UsagePrice:
    """Estimated savings and the expiry of the rates used."""

    saved: Decimal
    baseline: Decimal
    expires_at: float
    models: dict[str, tuple[Decimal, TokenUsage]]


@dataclass(frozen=True)
class EntryPrice:
    """Validated comparison for a single usage entry."""

    actual: Decimal
    baseline_cost: Decimal
    baseline_model: str
    expires_at: float
    rerouted: bool


def price_usage_entry(document: dict, entry: object, cached: dict) -> EntryPrice | None:
    """Validate and price one entry against the same baseline used by the footer."""
    if not isinstance(entry, dict):
        return None
    usage, served, agent = entry.get("usage"), entry.get("served"), entry.get("agent")
    if not isinstance(agent, str) or not agent or not isinstance(served, str) or not served:
        return None
    if not isinstance(usage, dict) or not _valid_token_usage(usage):
        return None
    # Hosted GPT translations drop Claude 1h cache_control and bill base cache writes.
    tokens = TokenUsage.from_message_usage(
        usage, uncovered_writes_1h=not uses_base_cache_writes(served)
    )
    if not any(tokens):
        # Zero-token entries skip validation; keep the recorded baseline for display.
        routed = entry.get("routed")
        baseline = entry.get("baseline")
        if agent != "main" and routed is False:
            baseline = served
        if not isinstance(baseline, str) or not baseline:
            baseline = served
        return EntryPrice(Decimal(0), Decimal(0), baseline, float("inf"), False)
    routed = entry.get("routed")
    if agent != "main" and not isinstance(routed, bool):
        return None
    baseline = entry.get("baseline")
    if agent != "main" and not routed:
        baseline = served
    elif (
        document["version"] == 1
        and entry.get("before_user_switch") is not False
        and baseline != document.get("start_model")
    ):
        return None
    if not isinstance(baseline, str) or not baseline:
        return None
    served_key, baseline_key = model_key(served), model_key(baseline)
    costs = _response_costs(
        {key: price for key, (price, _) in cached.items()}, served_key, baseline_key, tokens
    )
    if costs is None:
        return None
    return EntryPrice(
        costs[0],
        costs[1],
        baseline,
        min(cached[served_key][1], cached[baseline_key][1]),
        served_key != baseline_key,
    )


def price_usage_entries(
    document: dict, entries: list, *, price_cache: Path, require_change: bool = True
) -> UsagePrice | None:
    """Price validated entries; callers must establish their completeness and scope."""
    cached = read_price_cache_with_expiry(price_cache)
    if cached is None:
        return None
    actual_total = baseline_total = Decimal(0)
    expires_at = float("inf")
    rerouted = False
    models: dict[str, tuple[Decimal, TokenUsage]] = {}
    for entry in entries:
        result = price_usage_entry(document, entry, cached)
        if result is None:
            return None
        actual_total += result.actual
        baseline_total += result.baseline_cost
        expires_at = min(expires_at, result.expires_at)
        rerouted = rerouted or result.rerouted
        tokens = TokenUsage.from_message_usage(
            entry["usage"], uncovered_writes_1h=not uses_base_cache_writes(entry["served"])
        )
        if any(tokens):
            model = model_key(entry["served"])
            cost, previous = models.get(model, (Decimal(0), TokenUsage()))
            models[model] = (
                cost + result.actual,
                TokenUsage(*(a + b for a, b in zip(previous, tokens, strict=True))),
            )
    if (require_change and not rerouted) or baseline_total <= 0:
        return None
    return UsagePrice(baseline_total - actual_total, baseline_total, expires_at, models)


def savings_segment(saved: Decimal, baseline: Decimal) -> dict[str, object]:
    """The estimate's parts, for the mod to style: a saving, or an honest cost increase."""
    percent = (abs(saved) / baseline * 100).quantize(Decimal(1), rounding=ROUND_HALF_UP)
    magnitude = abs(saved)
    amount = (
        "<$0.01"
        if 0 < magnitude < _CENT
        else f"${magnitude.quantize(_CENT, rounding=ROUND_HALF_UP):,}"
    )
    return {"saved": saved >= 0, "amount": amount, "percent": f"{percent}%"}


def usage_output(usage_path: Path, *, price_cache: Path, baseline_session_start: bool) -> str:
    """Savings and the matching usage breakdown, priced from one cache snapshot."""
    # The mod must get a parseable line whatever goes wrong.
    _ = baseline_session_start
    output: dict[str, object] = {"savings": None}
    try:
        computed = _read_usage_price(usage_path, price_cache=price_cache)
        if computed is not None:
            valid_for_ms = int((computed.expires_at - time.time()) * 1000)
            if valid_for_ms > 0:
                output = {
                    "savings": savings_segment(computed.saved, computed.baseline),
                    "valid_for_ms": valid_for_ms,
                    "usage": {
                        "actual": str(computed.baseline - computed.saved),
                        "baseline": str(computed.baseline),
                        "models": [
                            {"model": model, "cost": str(cost), "tokens": tokens._asdict()}
                            for model, (cost, tokens) in computed.models.items()
                        ],
                    },
                }
    except Exception:  # noqa: BLE001
        pass
    return json.dumps(output)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog=MODULE, description="Price the Claude mod's token sums as a JSON line."
    )
    parser.add_argument("--usage", type=Path, required=True)
    parser.add_argument(
        "--write-usage", action="store_true", help="Save the JSON snapshot on stdin."
    )
    parser.add_argument(
        "--no-price", action="store_true", help="Skip the optional savings estimate."
    )
    parser.add_argument("--price-cache", type=Path, required=True)
    parser.add_argument("--baseline-session-start", action="store_true")
    args = parser.parse_args(argv)
    if args.write_usage:
        try:
            document = json.loads(sys.stdin.buffer.read())
            entries, pending = snapshot_fields(document)
            if pending is None or any(
                not isinstance(entry, dict) or not _valid_token_usage(entry.get("usage"))
                for entry in entries
            ):
                raise ValueError("unsupported savings usage snapshot")
            _write_usage(args.usage, document)
        except Exception:  # noqa: BLE001 - keep the snapshot in the mod for a later write
            print(json.dumps({"savings": None}))
            return 1
    if args.no_price:
        print(json.dumps({"savings": None}))
        return 0

    from ucode.smart_routing.session_env import effective_environment

    enabled = (
        effective_environment(agent=AGENT_CLAUDE).get(ENABLE_SMART_ROUTING_SAVINGS_ENV_VAR) == "1"
    )
    line = (
        usage_output(
            args.usage,
            price_cache=args.price_cache,
            baseline_session_start=args.baseline_session_start,
        )
        if enabled
        else json.dumps({"savings": None})
    )
    print(line)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
