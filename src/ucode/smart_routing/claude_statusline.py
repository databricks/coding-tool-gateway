"""The optional savings segment consumed by Claude status-line commands.

Render the mod's existing estimate from its process-local environment. The status
line never authenticates, refreshes prices, recalculates savings, or calls a model.
"""

from __future__ import annotations

import json
import math
import os
import re
import sys
import time
from collections.abc import Mapping
from pathlib import Path

from ucode.config_io import atomic_write_json
from ucode.constants import (
    AGENT_CLAUDE,
    ENABLE_SMART_ROUTING_ENV_VAR,
    ENABLE_SMART_ROUTING_SAVINGS_ENV_VAR,
    ENABLE_SUBAGENT_ROUTING_ENV_VAR,
)
from ucode.smart_routing.session_env import effective_environment, session_env_path

ESTIMATE_ENV_VAR = "UCODE_CLAUDE_SAVINGS"


def receipt_path(controls: Path) -> Path:
    return controls.with_suffix(".savings-rendered.json")


def render(payload: object, env: Mapping[str, str] | None = None) -> str:
    """Return a colored segment, or nothing when the estimate cannot be trusted."""
    try:
        if not isinstance(payload, dict):
            return ""
        session_id = payload.get("session_id")
        if not isinstance(session_id, str) or not session_id:
            return ""
        source = os.environ if env is None else env
        controls = session_env_path(source)
        if not controls.is_absolute():
            return ""
        segment = json.loads(source.get(ESTIMATE_ENV_VAR, ""))
        expires = segment.get("expires_at")
        amount = segment.get("amount")
        if (
            segment.get("version") != 1
            or segment.get("session_id") != session_id
            or segment.get("receipt") != str(receipt_path(controls))
            or type(segment.get("saved")) is not bool
            or segment.get("compact") is not True
            or type(expires) not in (float, int)
            or not math.isfinite(expires)
            or not time.time() * 1000 < expires <= time.time() * 1000 + 3000
            or not isinstance(amount, str)
            or re.fullmatch(r"<?\$(?:\d{1,3}(?:,\d{3})*|\d+)\.\d{2}", amount) is None
        ):
            return ""
        active = effective_environment(source, agent=AGENT_CLAUDE, strict=True)
        if active.get(ENABLE_SMART_ROUTING_SAVINGS_ENV_VAR) != "1" or not any(
            active.get(key) == "1"
            for key in (ENABLE_SMART_ROUTING_ENV_VAR, ENABLE_SUBAGENT_ROUTING_ENV_VAR)
        ):
            return ""
        label, background = ("savings", 42) if segment["saved"] else ("extra cost", 43)
        result = f"\x1b[1;30;{background}m {label}: {segment['amount']} \x1b[0m"
        # The mod keeps its full banner until a compatible status line has read this session.
        # Failed acknowledgement leaves that fallback visible; it does not hide the segment.
        try:
            receipt = receipt_path(controls)
            value = {"session_id": session_id}
            if not receipt.exists() or json.loads(receipt.read_text(encoding="utf-8")) != value:
                atomic_write_json(receipt, value, create_parent=False)
        except (OSError, ValueError, RuntimeError):
            pass
        return result
    except (OSError, ValueError, TypeError, KeyError, AttributeError, RuntimeError, OverflowError):
        return ""


def main() -> int:
    from ucode import tls

    tls.apply()
    try:
        payload = json.loads(sys.stdin.buffer.read(1024 * 1024))
    except (OSError, ValueError):
        return 0
    print(render(payload), end="")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
