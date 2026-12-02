"""Codex orchestration contract library for the Smart Router Orchestrator hook.

The bundled Codex skill carries the delegated owner contract between marker
comments; ``bound_owner_contract`` extracts it in its hash-bound marked form so
launch-time contexts can hand the exact contract to the controlling session.
The orchestrator prompt hook (``orchestrator.hook_output``) is the caller: it
delivers the marked contract each turn, and the parent carries it into every
child brief. No local request relay is involved.
"""

from __future__ import annotations

import hashlib
from collections.abc import Mapping
from typing import Any

_OWNER_CONTRACT_BEGIN = "<!-- DELEGATED_OWNER_CONTRACT_BEGIN -->"
_OWNER_CONTRACT_END = "<!-- DELEGATED_OWNER_CONTRACT_END -->"


def bound_owner_contract(binding: Mapping[str, Any]) -> str | None:
    body = binding.get("body")
    if not isinstance(body, str) or hashlib.sha256(body.encode("utf-8")).hexdigest() != binding.get(
        "sha256"
    ):
        raise ValueError("owner contract requires the complete hash-bound skill")
    if _OWNER_CONTRACT_BEGIN not in body and _OWNER_CONTRACT_END not in body:
        return None
    if (
        body.count(_OWNER_CONTRACT_BEGIN) != 1
        or body.count(_OWNER_CONTRACT_END) != 1
        or body.index(_OWNER_CONTRACT_BEGIN) >= body.index(_OWNER_CONTRACT_END)
    ):
        raise ValueError("owner contract markers must form exactly one ordered pair")
    contract = body.split(_OWNER_CONTRACT_BEGIN, 1)[1].split(_OWNER_CONTRACT_END, 1)[0].strip()
    if not contract:
        raise ValueError("owner contract must not be empty")
    digest = hashlib.sha256(contract.encode("utf-8")).hexdigest()
    return f'<delegated_owner_contract sha256="{digest}">\n{contract}\n</delegated_owner_contract>'
