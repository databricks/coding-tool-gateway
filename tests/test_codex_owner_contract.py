"""Offline tests for the hook-delivered Codex orchestration owner contract."""

from __future__ import annotations

import hashlib
import json
from decimal import Decimal
from pathlib import Path

import pytest

from ucode import skills
from ucode.constants import (
    AGENT_CLAUDE,
    AGENT_CODEX,
    SMART_ROUTER_CONFIG_VERSION_ENV_VAR,
)
from ucode.smart_routing import config, orchestrator, session_env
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


def _delivered_skill() -> str:
    """The skill text the hook actually reads.

    The venv's site-packages carries its own skills snapshot, which may lag the
    checkout (CI restores a cached venv keyed by uv.lock and pyproject only), so
    expectations must follow this source rather than the repository file.
    """
    entrypoint = skills.skill_entrypoint(orchestrator.skill_directory(), AGENT_CODEX)
    return entrypoint.read_text(encoding="utf-8")


def test_codex_context_carries_the_full_workflow_and_forwarding_instruction(monkeypatch):
    context = _context(monkeypatch, agent=AGENT_CODEX, version=config.SUBAGENT_ORCH_V2)
    workflow = _delivered_skill()

    assert "Smart Router Orchestrator is on for this session" in context
    assert "If the workflow is truncated and not already in context" in context
    directory = orchestrator.skill_directory()
    assert f"Skill directory: {directory}" in context
    # The delivered workflow is the complete skill file, not a truncated copy.
    assert workflow in context
    # The appendix follows the skill the hook actually read: one forwarding
    # instruction when it carries a contract, none when it does not.
    contract = bound_owner_contract(
        {"body": workflow, "sha256": hashlib.sha256(workflow.encode()).hexdigest()}
    )
    if contract is None:
        assert FORWARDING_INSTRUCTION not in context
    else:
        assert context.count(FORWARDING_INSTRUCTION) == 1
        assert workflow.count(CONTRACT_MARKER) == context.count(CONTRACT_MARKER)
        assert "<delegated_owner_contract sha256=" not in context


def test_compact_hook_delivers_the_same_owner_contract_context(monkeypatch):
    compact = {"hook_event_name": "SessionStart", "source": "compact", "session_id": "s1"}
    _enable_orchestration(monkeypatch, version=config.SUBAGENT_ORCH_V1)

    output = orchestrator.hook_output(compact, agent=AGENT_CODEX)

    context = output["hookSpecificOutput"]["additionalContext"]
    workflow = _delivered_skill()
    assert workflow in context
    contract = bound_owner_contract(
        {"body": workflow, "sha256": hashlib.sha256(workflow.encode()).hexdigest()}
    )
    if contract is not None:
        assert context.count(FORWARDING_INSTRUCTION) == 1


def test_unreadable_or_corrupt_skill_never_activates(monkeypatch, tmp_path):
    _enable_orchestration(monkeypatch, version=config.SUBAGENT_ORCH_V1)
    monkeypatch.setattr(
        skills, "skill_entrypoint", lambda directory, agent: Path("/nonexistent/SKILL.codex.md")
    )
    assert orchestrator.hook_output(_prompt_payload(), agent=AGENT_CODEX) is None

    corrupt = tmp_path / "SKILL.codex.md"
    corrupt.write_text(
        SHIPPED_SKILL.replace("DELEGATED_OWNER_CONTRACT_END", "DELEGATED_OWNER_CONTRACT_CLOSE"),
        encoding="utf-8",
    )
    monkeypatch.setattr(skills, "skill_entrypoint", lambda directory, agent: corrupt)
    assert orchestrator.hook_output(_prompt_payload(), agent=AGENT_CODEX) is None


def test_claude_context_carries_the_workflow_without_the_codex_appendix(monkeypatch):
    context = _context(monkeypatch, agent=AGENT_CLAUDE, version=config.SUBAGENT_ORCH_V1)

    assert "Smart Router Orchestrator is on for this session" in context
    assert orchestrator.CLAUDE_AGENT_DESCRIPTION in context
    # Claude children receive their contract in the Task prompt, not this appendix.
    assert FORWARDING_INSTRUCTION not in context


@pytest.mark.parametrize("agent", [AGENT_CLAUDE, AGENT_CODEX])
def test_active_context_names_its_source_and_defers_to_caller_instructions(agent):
    context = orchestrator.active_context(agent)
    assert context is not None

    # The notice names its source, its precedence rule, and its own agent's instruction
    # surfaces — never the other agent's.
    notice = context.split("Skill directory:", 1)[0]
    assert "Unity Gateway" in notice
    assert "take precedence" in notice
    documents = "CLAUDE.md" if agent == AGENT_CLAUDE else "AGENTS.md"
    other = "AGENTS.md" if agent == AGENT_CLAUDE else "CLAUDE.md"
    assert documents in notice
    assert other not in notice


@pytest.mark.parametrize("answer_delivery", [False, True])
@pytest.mark.parametrize("event", ["prompt", "compact", "resume"])
def test_claude_context_fits_claude_codes_additional_context_limit(
    monkeypatch, tmp_path, answer_delivery, event, record_property
):
    # Over the limit, Claude Code shows the model only a file pointer and a 2K preview.
    _enable_orchestration(monkeypatch, version=config.SUBAGENT_ORCH_V1)
    marker = (
        orchestrator.session_env_path().parent / orchestrator.claude_answer_delivery.CAPABILITY_FILE
    )
    if answer_delivery:
        marker.touch()
    # Measure the complete delivered output, including its id, at a long install path.
    deep = tmp_path / ("d" * 120) / "skills" / "smart-router-orchestrator"
    # CI may restore a venv containing main's old bundled skill; measure this checkout.
    shipped = Path(__file__).parents[1] / "skills" / skills.SMART_ROUTER_ORCHESTRATOR_SKILL
    deep.mkdir(parents=True)
    (deep / "SKILL.claude.md").write_text(
        (shipped / "SKILL.claude.md").read_text(encoding="utf-8"), encoding="utf-8"
    )
    monkeypatch.setattr(orchestrator, "skill_directory", lambda: deep)
    payload = (
        _prompt_payload()
        if event == "prompt"
        else {"hook_event_name": "SessionStart", "source": event, "session_id": "s1"}
    )
    output = orchestrator.hook_output(payload, agent=AGENT_CLAUDE)
    if event == "resume":
        assert output is None
        output = orchestrator.hook_output(_prompt_payload(), agent=AGENT_CLAUDE)

    context = output["hookSpecificOutput"]["additionalContext"]
    record_property("context_characters", len(context))
    record_property("skill_directory_characters", len(str(deep)))
    assert context.startswith(orchestrator.CONTEXT_ID_PREFIX)
    assert "## Integrate and verify" in context
    assert len(context) <= orchestrator.CLAUDE_ADDITIONAL_CONTEXT_LIMIT
    assert orchestrator.CLAUDE_ADDITIONAL_CONTEXT_LIMIT - len(context) >= 200


def test_claude_context_omits_the_skill_frontmatter(monkeypatch):
    context = _context(monkeypatch, agent=AGENT_CLAUDE, version=config.SUBAGENT_ORCH_V1)

    assert "argument-hint:" not in context
    assert "# Smart Router Orchestrator" in context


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


def test_shipped_codex_skill_closes_only_running_children():
    normalized = " ".join(SHIPPED_SKILL.split())
    assert "Close only a child that is still running and must be stopped" in normalized
    assert "a child whose result has returned needs no close call" in normalized


def test_reviewer_decline_explains_missing_prices(monkeypatch):
    monkeypatch.setattr(orchestrator, "_delegating_turn", lambda *_args: True)
    monkeypatch.setattr(orchestrator, "_orchestrator_context", lambda *_args: ("root", {}))
    payload = {"session_id": "s1", "tool_input": {"subagent_type": "reviewer"}}

    reason = orchestrator.selective_decline(payload, "child", agent=AGENT_CLAUDE)

    assert reason is not None
    assert "prices are unavailable" in reason
    assert "not cheaper" not in reason


def test_explorer_filter_log_records_empty_menu_and_root_fallback(monkeypatch, tmp_path):
    monkeypatch.setattr(orchestrator, "_delegating_turn", lambda *_args: True)
    monkeypatch.setattr(orchestrator, "_orchestrator_context", lambda *_args: ("root", {"rate": 1}))
    monkeypatch.setattr(
        orchestrator, "_blended", lambda _prices, model: Decimal(10 if model == "root" else 100)
    )
    monkeypatch.setattr(orchestrator, "session_env_path", lambda: tmp_path / "env.json")
    payload = {"session_id": "s1", "tool_input": {"subagent_type": "explorer"}}

    assert orchestrator.explorer_route_models(payload, ["costly"], agent=AGENT_CLAUDE) == []
    record = json.loads((tmp_path / orchestrator.EXPLORER_FILTER_LOG).read_text())
    assert record["offered"] == []
    assert record["fallback_root_model"] is True


def test_session_marker_replaces_complete_json_atomically(monkeypatch, tmp_path):
    from ucode import config_io

    monkeypatch.setattr(orchestrator, "session_env_path", lambda: tmp_path / "env.json")
    payload = {"session_id": "s1"}
    marker = orchestrator._delegation_marker(payload)
    marker.write_text('{"existing": true}', encoding="utf-8")
    snapshots = []
    replace = config_io.replace_file

    def observe_replace(source, target):
        snapshots.append(json.loads(marker.read_text(encoding="utf-8")))
        replace(source, target)

    monkeypatch.setattr(config_io, "replace_file", observe_replace)
    orchestrator._mark_session(payload, "delegate")

    assert snapshots == [{"existing": True}]
    assert json.loads(marker.read_text(encoding="utf-8")) == {"existing": True, "delegate": True}
