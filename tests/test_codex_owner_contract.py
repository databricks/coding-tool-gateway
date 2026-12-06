"""Offline tests for the hook-delivered Codex orchestration owner contract."""

from __future__ import annotations

import hashlib
from pathlib import Path

import pytest

from ucode.constants import (
    SMART_ROUTER_CONFIG_VERSION_ENV_VAR,
)
from ucode.smart_routing import orchestrator, session_env
from ucode.smart_routing.orchestrator import bound_owner_contract

SHIPPED_SKILL = (
    Path(__file__).parents[1] / "skills/smart-router-orchestrator/SKILL.codex.md"
).read_text(encoding="utf-8")
CONTRACT_MARKER = "<!-- DELEGATED_OWNER_CONTRACT_BEGIN -->"
FORWARDING_INSTRUCTION = "This harness does not deliver the owner contract to children directly."

MARKER_SKILL = (
    "# Orchestration\n\n"
    "<!-- DELEGATED_OWNER_CONTRACT_BEGIN -->\n"
    "Every delegated owner executes its task through verified completion.\n"
    "<!-- DELEGATED_OWNER_CONTRACT_END -->\n"
)
NO_MARKER_SKILL = "# Orchestration without a contract block.\n"


def _digest(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()


def _enable_orchestration(monkeypatch, *, version: str) -> None:
    monkeypatch.setenv(SMART_ROUTER_CONFIG_VERSION_ENV_VAR, version)
    controls: dict[str, str] = {}
    session_env.start_session(controls)
    for key, value in controls.items():
        monkeypatch.setenv(key, value)


def _prompt_payload() -> dict:
    return {"hook_event_name": "UserPromptSubmit", "session_id": "s1", "prompt": "fix the parser"}


def _context(monkeypatch, *, agent: str, version: str, payload=None) -> str | None:
    _enable_orchestration(monkeypatch, version=version)
    output = orchestrator.hook_output(payload or _prompt_payload(), agent=agent)
    if output is None:
        return None
    return output["hookSpecificOutput"]["additionalContext"]


def test_bound_owner_contract_extracts_the_hash_bound_marked_form():
    contract = bound_owner_contract({"body": MARKER_SKILL, "sha256": _digest(MARKER_SKILL)})

    assert contract is not None
    inner = (
        MARKER_SKILL.split(CONTRACT_MARKER, 1)[1]
        .split("<!-- DELEGATED_OWNER_CONTRACT_END -->", 1)[0]
        .strip()
    )
    digest = hashlib.sha256(inner.encode()).hexdigest()
    assert contract == (
        f'<delegated_owner_contract sha256="{digest}">\n{inner}\n</delegated_owner_contract>'
    )


def test_bound_owner_contract_requires_the_complete_hash_bound_skill():
    with pytest.raises(ValueError, match="hash-bound"):
        bound_owner_contract({"body": MARKER_SKILL, "sha256": "wrong"})
    broken = MARKER_SKILL.replace("DELEGATED_OWNER_CONTRACT_END", "DELEGATED_OWNER_CONTRACT_CLOSE")
    with pytest.raises(ValueError, match="ordered pair"):
        bound_owner_contract({"body": broken, "sha256": _digest(broken)})
    empty = MARKER_SKILL.replace(
        "Every delegated owner executes its task through verified completion.", ""
    )
    with pytest.raises(ValueError, match="empty"):
        bound_owner_contract({"body": empty, "sha256": _digest(empty)})


def test_bound_owner_contract_skips_skills_without_contract_markers():
    assert (
        bound_owner_contract({"body": NO_MARKER_SKILL, "sha256": _digest(NO_MARKER_SKILL)}) is None
    )


def test_shipped_skill_carries_at_most_one_intact_owner_contract():
    if CONTRACT_MARKER in SHIPPED_SKILL:
        assert (
            bound_owner_contract({"body": SHIPPED_SKILL, "sha256": _digest(SHIPPED_SKILL)})
            is not None
        )
    else:
        assert "<!-- DELEGATED_OWNER_CONTRACT_END -->" not in SHIPPED_SKILL
