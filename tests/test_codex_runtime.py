"""Offline tests for the hook-delivered Codex orchestration owner contract."""

from __future__ import annotations

import hashlib
from pathlib import Path

import pytest

from ucode import skills
from ucode.constants import (
    AGENT_CLAUDE,
    AGENT_CODEX,
    SMART_ROUTER_CONFIG_VERSION_ENV_VAR,
)
from ucode.smart_routing import config, orchestrator, session_env
from ucode.smart_routing.codex_runtime import bound_owner_contract

BUNDLED_SKILL = (
    Path(__file__).parents[1] / "skills/smart-router-orchestrator/SKILL.codex.md"
).read_text(encoding="utf-8")
BUNDLED_SKILL_HASH = hashlib.sha256(BUNDLED_SKILL.encode()).hexdigest()
CONTRACT_MARKER = "<!-- DELEGATED_OWNER_CONTRACT_BEGIN -->"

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


def _context(monkeypatch, *, agent: str, version: str) -> str:
    _enable_orchestration(monkeypatch, version=version)
    output = orchestrator.hook_output(_prompt_payload(), agent=agent)
    assert output is not None
    return output["hookSpecificOutput"]["additionalContext"]


def test_hook_delivers_the_hash_bound_owner_contract_each_codex_turn(monkeypatch):
    context = _context(monkeypatch, agent=AGENT_CODEX, version=config.SUBAGENT_ORCH_V2)
    # Every turn rebuilds the same complete activation context.
    replay = _context(monkeypatch, agent=AGENT_CODEX, version=config.SUBAGENT_ORCH_V2)
    assert context == replay

    assert BUNDLED_SKILL in context
    if CONTRACT_MARKER in BUNDLED_SKILL:
        contract = bound_owner_contract({"body": BUNDLED_SKILL, "sha256": BUNDLED_SKILL_HASH})
        assert contract is not None
        # The parent carries the marked contract into each child brief; the hook
        # delivers it exactly once per turn.
        assert context.count(contract) == 1
        assert "does not deliver the owner contract to children directly" in context
    else:
        assert "<delegated_owner_contract" not in context


def test_hook_context_carries_the_full_workflow_and_truncation_self_heal(monkeypatch):
    context = _context(monkeypatch, agent=AGENT_CODEX, version=config.SUBAGENT_ORCH_V1)
    assert "If the workflow is truncated and not already in context" in context
    directory = orchestrator.skill_directory()
    entrypoint = skills.skill_entrypoint(directory, AGENT_CODEX)
    assert f"Skill directory: {directory}" in context
    # The delivered workflow is the complete skill file, not a truncated copy.
    assert entrypoint.read_text(encoding="utf-8") in context


def test_claude_context_carries_the_workflow_without_the_codex_contract(monkeypatch):
    context = _context(monkeypatch, agent=AGENT_CLAUDE, version=config.SUBAGENT_ORCH_V1)
    assert "Smart Router Orchestrator is on for this session" in context
    assert orchestrator.CLAUDE_AGENT_DESCRIPTION in context
    # Claude children receive their contract in the Task prompt, not this appendix.
    assert "<delegated_owner_contract" not in context


def test_bound_owner_contract_extracts_the_hash_bound_marked_form():
    contract = bound_owner_contract({"body": MARKER_SKILL, "sha256": _digest(MARKER_SKILL)})

    assert contract is not None
    inner = (
        MARKER_SKILL.split(CONTRACT_MARKER, 1)[1]
        .split("<!-- DELEGATED_OWNER_CONTRACT_END -->", 1)[0]
        .strip()
    )
    digest = hashlib.sha256(inner.encode()).hexdigest()
    assert (
        contract
        == f'<delegated_owner_contract sha256="{digest}">\n{inner}\n</delegated_owner_contract>'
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
