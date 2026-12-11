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
    SMART_ROUTER_ORCHESTRATOR_PRICE_CACHE_ENV_VAR,
    SMART_ROUTER_ORCHESTRATOR_ROOT_MODEL_ENV_VAR,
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


def _compact_payload() -> dict:
    return {"hook_event_name": "SessionStart", "source": "compact", "session_id": "s1"}


def _context(monkeypatch, *, agent: str, version: str, payload=None) -> str | None:
    _enable_orchestration(monkeypatch, version=version)
    # The prompt-time context comes from the routing hook, so the session context is
    # the one the compact event still delivers.
    output = orchestrator.hook_output(payload or _compact_payload(), agent=agent)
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


def test_codex_context_carries_the_compact_workflow_and_owner_contract(monkeypatch):
    context = _context(monkeypatch, agent=AGENT_CODEX, version=config.SUBAGENT_ORCH_V2)
    workflow = _delivered_skill()

    assert "Smart Router Orchestrator is on for this session" in context
    assert "If the workflow is truncated and not already in context" in context
    directory = orchestrator.skill_directory()
    assert f"Skill directory: {directory}" in context
    # The compact rules replace the inlined skill file; the marked owner contract is
    # the only skill excerpt that carries over, and the appendix states how it
    # reaches children now that no relay delivers it as a trusted message.
    assert orchestrator.COMPACT_WORKFLOW in context
    assert workflow not in context
    contract = bound_owner_contract({"body": workflow, "sha256": _digest(workflow)})
    if contract is None:
        assert FORWARDING_INSTRUCTION not in context
    else:
        assert contract in context
        assert FORWARDING_INSTRUCTION not in context
        assert "Include the marked owner contract above in every child brief." in context
    for text in (
        orchestrator.THIN_ROOT_GUIDANCE,
        orchestrator.FAST_DISPATCH_GUIDANCE,
        orchestrator.VERBATIM_BRIEF_GUIDANCE,
        orchestrator.REVIEW_ROLE_GUIDANCE,
        orchestrator.TERSE_ROOT_GUIDANCE,
    ):
        assert text in context


def test_compact_hook_delivers_the_same_owner_contract_context(monkeypatch):
    compact = {"hook_event_name": "SessionStart", "source": "compact", "session_id": "s1"}
    _enable_orchestration(monkeypatch, version=config.SUBAGENT_ORCH_V1)

    output = orchestrator.hook_output(compact, agent=AGENT_CODEX)

    context = output["hookSpecificOutput"]["additionalContext"]
    assert orchestrator.COMPACT_WORKFLOW in context
    skill = _delivered_skill()
    contract = bound_owner_contract({"body": skill, "sha256": _digest(skill)})
    if contract is not None:
        assert contract in context
        assert "Include the marked owner contract above in every child brief." in context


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


def test_claude_context_carries_the_compact_workflow_without_the_codex_appendix(monkeypatch):
    context = _context(monkeypatch, agent=AGENT_CLAUDE, version=config.SUBAGENT_ORCH_V1)

    assert "Smart Router Orchestrator is on for this session" in context
    assert orchestrator.CLAUDE_AGENT_DESCRIPTION not in context
    assert orchestrator.COMPACT_WORKFLOW in context
    # Claude children receive their contract in the Task prompt, not this appendix.
    assert FORWARDING_INSTRUCTION not in context
    assert "Include the marked owner contract above in every child brief." not in context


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


def _tool(name: str, **extra) -> dict:
    return {"hook_event_name": "PreToolUse", "session_id": "s1", "tool_name": name, **extra}


@pytest.mark.parametrize("agent", [AGENT_CLAUDE, AGENT_CODEX])
def test_compact_workflow_omits_the_skill_delegation_gate(monkeypatch, agent):
    context = _context(monkeypatch, agent=agent, version=config.SUBAGENT_ORCH_V2)
    skill = skills.skill_entrypoint(orchestrator.skill_directory(), agent).read_text(
        encoding="utf-8"
    )
    # The shipped skill carries the gate; the compact rules replace it, so the delivered
    # context is a small fraction of the skill it no longer inlines.
    assert "## Delegation gate" in skill and "| Role |" in skill
    assert context is not None
    assert "## Delegation gate" not in context
    assert "| Role |" not in context
    assert len(context) < len(skill)


def test_hook_main_fails_open_on_a_malformed_payload(monkeypatch, capsys):
    import io
    import sys

    monkeypatch.setattr(sys, "argv", ["orchestrator", "--agent", "claude"])
    for raw in (
        '{"hook_event_name": "PreToolUse", "tool_name": 7, "tool_input": {"a": {1, 2}}}',
        "[1]",
        "{",
    ):
        monkeypatch.setattr(sys, "stdin", io.StringIO(raw))
        orchestrator.main()
        assert "deny" not in capsys.readouterr().out
    monkeypatch.setattr(orchestrator, "hook_output", lambda *a, **k: 1 / 0)
    monkeypatch.setattr(sys, "stdin", io.StringIO('{"hook_event_name": "PreToolUse"}'))
    orchestrator.main()
    assert capsys.readouterr().out == ""


def _feature_on(monkeypatch) -> None:
    _enable_orchestration(monkeypatch, version=config.SUBAGENT_ORCH_V2)
    monkeypatch.setenv("ENABLE_SMART_ROUTER_ORCHESTRATOR", "1")


def test_claude_explorer_spawns_route_with_the_unchanged_menu(monkeypatch):
    from ucode.smart_routing import routing, v2

    _enable_orchestration(monkeypatch, version=config.SUBAGENT_ORCH_V2)
    monkeypatch.setenv("ENABLE_SMART_ROUTER_ORCHESTRATOR", "1")
    models = [
        "databricks-claude-opus-5-5",
        "system.ai.claude-haiku-5-5",
        "databricks-glm-5-3-flash",
    ]
    offered: list = []

    def select(workspace, token, task, route_options, **kwargs):
        offered.extend(route_options)
        return routing.RoutingDecision(model="databricks-glm-5-3-flash", rationale="r"), None

    monkeypatch.setattr(routing, "select_route", select)
    payload = {
        "session_id": "s1",
        "tool_use_id": "t1",
        "tool_name": "Agent",
        "tool_input": {"subagent_type": "ug-smart-router:explorer", "prompt": "collect hunks"},
    }
    route = v2.route_claude_subagent(
        payload, workspace="https://w", token="t", available_models=models
    )
    assert route is not None and route["model"] == "databricks-glm-5-3-flash"
    assert [model for model, _ in offered] == [
        model for model, _ in v2._claude_route_options(models)
    ]


_CLAUDE_MENU = [
    "databricks-claude-opus-5-5",
    "databricks-claude-sonnet-5-5",
    "system.ai.gpt-6-luna",
    "system.ai.glm-5-3-flash",
]


def _priced_root(monkeypatch, agent: str) -> None:
    """Point the gates at the launcher's root model and a live price cache for this session."""
    from decimal import Decimal

    from ucode.smart_routing import pricing

    root = "databricks-claude-opus-5-5" if agent == AGENT_CLAUDE else "system.ai.gpt-6-2-sol"
    monkeypatch.setenv(SMART_ROUTER_ORCHESTRATOR_ROOT_MODEL_ENV_VAR, root)
    cache = session_env.session_env_path().with_name("model-prices-test.json")
    expensive = pricing.ModelPrice(
        input=Decimal("4"),
        output=Decimal("20"),
        cache_read=Decimal("0.2"),
        cache_write_5m=Decimal("5"),
    )
    cheap = pricing.ModelPrice(
        input=Decimal("0.5"),
        output=Decimal("2"),
        cache_read=Decimal("0.05"),
        cache_write_5m=Decimal("0.5"),
    )
    pricing.write_price_cache(
        cache,
        {
            "claude-opus-5-5": expensive,
            "gpt-6-2-sol": expensive,
            "gpt-6-luna": cheap,
            "glm-5-3-flash": cheap,
        },
    )
    monkeypatch.setenv(SMART_ROUTER_ORCHESTRATOR_PRICE_CACHE_ENV_VAR, str(cache))


@pytest.mark.parametrize(("agent", "field"), [(AGENT_CLAUDE, "prompt"), (AGENT_CODEX, "message")])
def test_the_user_task_attaches_verbatim_to_owner_briefs(monkeypatch, agent, field):
    context = _context(monkeypatch, agent=agent, version=config.SUBAGENT_ORCH_V2)
    assert orchestrator.VERBATIM_BRIEF_GUIDANCE in context
    # The delegating turn comes last: it writes this session's turn state.
    _delegating_turn(monkeypatch, agent)
    spawn = {"session_id": "s1", "tool_input": {field: "Own the parser fix."}}
    composed = orchestrator.with_verbatim_brief(spawn, agent=agent)
    assert composed["tool_input"][field] == (
        f"fix the parser\n\n{orchestrator.VERBATIM_BRIEF_NOTE} Own the parser fix."
    )
    assert spawn["tool_input"][field] == "Own the parser fix."
    # A later prompt is the task its own turn's briefs carry.
    orchestrator.hook_output({**_prompt_payload(), "prompt": "add a test"}, agent=agent)
    assert orchestrator.with_verbatim_brief(spawn, agent=agent)["tool_input"][field] == (
        f"add a test\n\n{orchestrator.VERBATIM_BRIEF_NOTE} Own the parser fix."
    )
    explorer = {"session_id": "s1", "tool_input": {"agent_type": "explorer", field: "find X"}}
    assert orchestrator.with_verbatim_brief(explorer, agent=agent) is explorer
    restated = {"session_id": "s1", "tool_input": {field: "add a test now"}}
    assert orchestrator.with_verbatim_brief(restated, agent=agent) is restated


@pytest.mark.parametrize(
    ("agent", "high", "low"),
    [
        (AGENT_CLAUDE, "databricks-claude-opus-5-5", "system.ai.gpt-6-luna"),
        (AGENT_CODEX, "system.ai.gpt-6-1-sol", "system.ai.gpt-6-luna"),
    ],
)
def test_native_branch_injects_nothing_and_delegate_branch_pins_the_pick(
    monkeypatch, agent, high, low
):
    _feature_on(monkeypatch)
    _priced_root(monkeypatch, agent)
    prompt = {**_prompt_payload(), "session_id": "native"}
    assert orchestrator.prompt_route_output(prompt, high, "hard", agent=agent) is None
    assert orchestrator.hook_output(prompt, agent=agent) is None
    assert session_env.effective_environment(agent=agent)["ENABLE_SMART_ROUTER_ORCHESTRATOR"] == "1"
    assert orchestrator.native_turn()
    for tool in ("Read", "exec_command", "Agent", "spawn_agent"):
        assert (
            orchestrator.hook_output({**_tool(tool), "session_id": "native"}, agent=agent) is None
        )
    assert orchestrator.prompt_route_output(prompt, None, "", agent=agent) is None

    _feature_on(monkeypatch)  # the delegating session has its own session controls
    _priced_root(monkeypatch, agent)
    delegate = {**_prompt_payload(), "session_id": "delegate"}
    output = orchestrator.prompt_route_output(delegate, low, "easy", agent=agent)
    context = output["hookSpecificOutput"]["additionalContext"]
    assert context.endswith(orchestrator.PROMPT_DELEGATE_CONTEXT[agent])
    # Routed prompts get no orchestrator-hook context, so the delegate turn carries the workflow.
    assert orchestrator.active_context(agent) in context
    assert orchestrator.hook_output(delegate, agent=agent) is None
    owner = {"session_id": "delegate", "tool_input": {"prompt": "Do the task."}}
    assert orchestrator.pinned_pick(owner, agent=agent) == (low, "easy")
    explorer = {"session_id": "delegate", "tool_input": {"agent_type": "explorer", "message": "x"}}
    assert orchestrator.pinned_pick(explorer, agent=agent) is None


def test_codex_owner_spawn_uses_the_pinned_pick_without_routing(monkeypatch):
    from ucode.smart_routing import codex_routing

    _feature_on(monkeypatch)
    _priced_root(monkeypatch, AGENT_CODEX)
    orchestrator.prompt_route_output(
        _prompt_payload(), "system.ai.gpt-6-luna", "easy", agent=AGENT_CODEX
    )

    def no_router(*args, **kwargs):
        raise AssertionError("the pinned owner must not route again")

    monkeypatch.setattr(codex_routing, "request_routing_decision", no_router)
    payload = {
        "session_id": "s1",
        "tool_use_id": "t1",
        "tool_name": "spawn_agent",
        "tool_input": {"agent_type": "worker", "message": "Do the task."},
    }
    output = codex_routing.route_pre_tool_use(
        payload, workspace="https://w", token="t", available_models=["system.ai.gpt-6-luna"]
    )
    updated = output["hookSpecificOutput"]["updatedInput"]
    assert updated["model"] == codex_routing.codex_model_id("system.ai.gpt-6-luna")
    assert updated["message"].startswith("fix the parser")


def test_the_prompt_route_hook_registers_only_when_orchestrating(monkeypatch):
    from ucode.smart_routing import claude_hooks, codex_hooks

    state = {
        "workspace": "https://w.example.com",
        "claude_models": {"a": "m1"},
        "codex_models": ["m2"],
    }
    monkeypatch.setenv("ENABLE_SMART_ROUTER_ORCHESTRATOR", "1")
    monkeypatch.setenv("ENABLE_SMART_ROUTING_V2", "1")
    monkeypatch.setenv("ENABLE_SMART_ROUTING_SUBAGENT_ONLY", "0")
    claude = claude_hooks._routing_hook_groups(state)["UserPromptSubmit"][0]["hooks"][0]["command"]
    assert "route-orch-prompt" in claude and "--host" in claude and "m1" in claude
    codex = codex_hooks._routing_hook_groups(state)["UserPromptSubmit"][0]["hooks"][0]["command"]
    assert "route-orch-prompt" in codex and "--host" in codex and "m2" in codex
    # A routing-only launch pays no per-prompt hook start.
    monkeypatch.setenv("ENABLE_SMART_ROUTER_ORCHESTRATOR", "0")
    assert "UserPromptSubmit" not in claude_hooks._routing_hook_groups(state)
    assert "UserPromptSubmit" not in codex_hooks._routing_hook_groups(state)


def test_cli_prompt_route_prints_the_delegate_context(monkeypatch, capsys):
    from ucode import cli
    from ucode.smart_routing import routing, v2

    _feature_on(monkeypatch)
    _priced_root(monkeypatch, AGENT_CLAUDE)
    monkeypatch.setattr(cli, "_router_hook_token", lambda *args: "t")
    monkeypatch.setattr(
        v2,
        "request_claude_routing_decision",
        lambda *args, **kwargs: (routing.RoutingDecision(model="system.ai.gpt-6-luna"), None),
    )
    cli._orchestrator_prompt_route(
        _prompt_payload(),
        agent=AGENT_CLAUDE,
        host="https://w",
        profile=None,
        use_pat=False,
        models=["system.ai.gpt-6-luna"],
        provider=None,
    )
    import json

    output = json.loads(capsys.readouterr().out)
    assert output["hookSpecificOutput"]["additionalContext"].endswith(
        orchestrator.PROMPT_DELEGATE_CONTEXT[AGENT_CLAUDE]
    )


def test_roles_only_registry_registers_and_routes_the_model_at_spawn(monkeypatch, tmp_path):
    from ucode.smart_routing import v2

    _feature_on(monkeypatch)
    v2._write_routed_claude_plugin(
        tmp_path, ["databricks-gpt-6-luna", "databricks-claude-opus-5-5"]
    )
    agents = sorted(path.stem for path in (tmp_path / "agents").glob("*.md"))
    assert agents == sorted(orchestrator.SINGLE_REGISTRY_ROLES)


def test_duplicate_hooks_dedupe_for_one_prompt_event_only(monkeypatch, capsys, tmp_path):
    from ucode import cli
    from ucode.smart_routing import routing, v2

    _feature_on(monkeypatch)
    _priced_root(monkeypatch, AGENT_CLAUDE)
    calls = []
    monkeypatch.setattr(cli, "_router_hook_token", lambda *args: "t")

    def decide(*args, **kwargs):
        calls.append(args)
        return routing.RoutingDecision(model="system.ai.gpt-6-luna"), None

    monkeypatch.setattr(v2, "request_claude_routing_decision", decide)
    transcript = tmp_path / "transcript.jsonl"
    transcript.write_text("{}\n", encoding="utf-8")
    event = {**_prompt_payload(), "transcript_path": str(transcript)}

    def route() -> None:
        cli._orchestrator_prompt_route(
            event,
            agent=AGENT_CLAUDE,
            host="https://w",
            profile=None,
            use_pat=False,
            models=["system.ai.gpt-6-luna"],
            provider=None,
        )

    for _ in range(3):  # duplicate hook registrations for one prompt event
        route()
    assert len(calls) == 1
    assert capsys.readouterr().out.count("additionalContext") == 1
    # The same text submitted again is a new turn: it routes again.
    transcript.write_text("{}\n{}\n", encoding="utf-8")
    route()
    assert len(calls) == 2


def test_child_and_repeated_codex_spawns_route_without_the_owner_pin(monkeypatch):
    """Child-initiated and repeated owner spawns route on their own, past the gates."""
    from ucode.smart_routing import codex_routing, routing

    _feature_on(monkeypatch)
    _delegating_turn(monkeypatch, AGENT_CODEX)
    routed = {"hookSpecificOutput": {"updatedInput": {"model": "databricks-claude-opus-5-5"}}}
    monkeypatch.setattr(routing, "route_spawn_tool", lambda *a, **k: routed)
    nested = {
        "session_id": "s1",
        "agent_id": "child-1",
        "tool_use_id": "t",
        "tool_name": "spawn_agent",
        "tool_input": {"agent_type": "worker", "message": "x"},
    }
    for _ in range(2):
        # A child's spawn carries no owner pin, so the router's pick stands and the
        # reviewer-only decline never fires for it.
        out = (
            codex_routing.route_pre_tool_use(
                nested, workspace="https://w", token="t", available_models=[]
            )
            or {}
        )
        assert (out.get("hookSpecificOutput") or {}).get("permissionDecision") != "deny"
        assert ((out.get("hookSpecificOutput") or {}).get("updatedInput") or {}).get(
            "model"
        ) == "databricks-claude-opus-5-5"
    # A repeated TOP-LEVEL owner spawn rides the turn's pick without re-routing.
    owner = {
        "session_id": "s1",
        "tool_use_id": "t2",
        "tool_name": "spawn_agent",
        "tool_input": {"agent_type": "worker", "message": "next step"},
    }
    out = (
        codex_routing.route_pre_tool_use(
            owner, workspace="https://w", token="t", available_models=[]
        )
        or {}
    )
    assert (out.get("hookSpecificOutput") or {}).get("permissionDecision") != "deny"
    assert ((out.get("hookSpecificOutput") or {}).get("updatedInput") or {}).get(
        "model"
    ) == "databricks-claude-opus-5-5"


def test_live_price_noise_and_missing_cache_creation(monkeypatch):
    """Rounded live rates keep an on-the-line pick excluded; absent cache creation bills as input."""
    from decimal import Decimal

    from ucode.smart_routing import pricing

    _feature_on(monkeypatch)
    monkeypatch.setenv(SMART_ROUTER_ORCHESTRATOR_ROOT_MODEL_ENV_VAR, "databricks-claude-opus-5-5")
    cache = session_env.session_env_path().with_name("model-prices-noise.json")
    root = pricing.ModelPrice(
        input=Decimal("4"),
        output=Decimal("20"),
        cache_read=Decimal("0.2"),
        cache_write_5m=Decimal("5"),
    )
    # The live API reports 0.1499995 for a 0.15 rate; unrounded, this model's blend lands
    # just under the 50% line and would hand off with no saving.
    at_line = pricing.ModelPrice(
        input=Decimal("2"),
        output=Decimal("4.15"),
        cache_read=Decimal("0.1499995"),
        cache_write_5m=Decimal("5"),
    )
    # Some served models publish no cache-creation rate: those tokens bill at the input rate.
    no_cache_creation = pricing.ModelPrice(
        input=Decimal("0.5"),
        output=Decimal("2"),
        cache_read=Decimal("0.05"),
        cache_write_5m=None,
    )
    pricing.write_price_cache(
        cache,
        {"claude-opus-5-5": root, "gpt-6-1-sol": at_line, "gpt-6-luna": no_cache_creation},
    )
    monkeypatch.setenv(SMART_ROUTER_ORCHESTRATOR_PRICE_CACHE_ENV_VAR, str(cache))
    payload = _prompt_payload()
    # Exactly half the session model's blended rate stays native.
    assert (
        orchestrator.prompt_route_output(payload, "system.ai.gpt-6-1-sol", "", agent=AGENT_CLAUDE)
        is None
    )
    # A model the API cannot price for cache creation is still pickable.
    output = orchestrator.prompt_route_output(
        payload, "system.ai.gpt-6-luna", "", agent=AGENT_CLAUDE
    )
    assert output["hookSpecificOutput"]["additionalContext"].endswith(
        orchestrator.PROMPT_DELEGATE_CONTEXT[AGENT_CLAUDE]
    )


def test_gates_read_the_launcher_root_and_live_prices(monkeypatch):
    """Unpriced picks stay native; the launcher's root and live cache drive the gates."""
    _feature_on(monkeypatch)
    payload = _prompt_payload()
    luna = "system.ai.gpt-6-luna"
    monkeypatch.delenv(SMART_ROUTER_ORCHESTRATOR_ROOT_MODEL_ENV_VAR, raising=False)
    monkeypatch.delenv(SMART_ROUTER_ORCHESTRATOR_PRICE_CACHE_ENV_VAR, raising=False)
    # No launcher root and no live prices: every pick is unpriced, so the turn stays native.
    assert orchestrator.prompt_route_output(payload, luna, "", agent=AGENT_CLAUDE) is None
    # The launcher's root plus the refresh's cache prices the pick under half the root.
    _priced_root(monkeypatch, AGENT_CLAUDE)
    output = orchestrator.prompt_route_output(payload, luna, "", agent=AGENT_CLAUDE)
    assert output["hookSpecificOutput"]["additionalContext"].endswith(
        orchestrator.PROMPT_DELEGATE_CONTEXT[AGENT_CLAUDE]
    )


def test_prompt_route_claim_is_shared_between_duplicate_hook_processes(monkeypatch, tmp_path):
    _feature_on(monkeypatch)
    transcript = tmp_path / "t.jsonl"
    transcript.write_text("{}\n", encoding="utf-8")
    event = {**_prompt_payload(), "transcript_path": str(transcript)}
    assert orchestrator.prompt_route_claim(event, agent=AGENT_CLAUDE) is True
    # A duplicate hook registration for the same prompt event sees this process's claim.
    assert orchestrator.prompt_route_claim(event, agent=AGENT_CLAUDE) is False
    # The claim lives beside the session controls, not in the shared temp directory.
    claims = list(session_env.session_env_path().parent.glob("orchestrator-prompt-routed-*"))
    assert len(claims) == 1


def test_prompt_routing_yields_to_an_installed_skill_the_user_is_running(monkeypatch):
    _feature_on(monkeypatch)
    _priced_root(monkeypatch, AGENT_CLAUDE)
    monkeypatch.setattr(orchestrator, "installed_skill_active", lambda payload: True)
    assert (
        orchestrator.prompt_route_output(
            _prompt_payload(), "system.ai.gpt-6-luna", "", agent=AGENT_CLAUDE
        )
        is None
    )
    owner = {"session_id": "s1", "tool_input": {"prompt": "Do the task."}}
    assert orchestrator.pinned_pick(owner, agent=AGENT_CLAUDE) is None
    assert orchestrator.hook_output(_tool("Read"), agent=AGENT_CLAUDE) is None


def test_no_tools_are_removed_for_claude_or_codex(monkeypatch, tmp_path):
    from ucode.smart_routing import v2

    _feature_on(monkeypatch)
    args = v2._claude_mod_launch_args({})
    assert not {"--disallowedTools", "--tools", "--allowedTools"} & set(args)
    v2._write_routed_claude_plugin(tmp_path, ["databricks-gpt-6-luna"])
    for role in (tmp_path / "agents").glob("*.md"):
        assert "\ntools:" not in role.read_text(encoding="utf-8").split("\n---\n", 1)[0]
    doc: dict = {"features": {"multi_agent_v2": True}}
    orchestrator.sync_hooks(doc, agent=AGENT_CODEX)
    assert doc["features"] == {"multi_agent_v2": True} and "web_search" not in doc


def test_every_prompt_routes_and_briefs_the_current_one(monkeypatch, capsys):
    from ucode import cli
    from ucode.smart_routing import routing, v2

    _feature_on(monkeypatch)
    _priced_root(monkeypatch, AGENT_CLAUDE)
    monkeypatch.setattr(cli, "_router_hook_token", lambda *args: "t")
    picks = iter(["system.ai.gpt-6-luna", "databricks-claude-opus-5-5", "system.ai.gpt-6-luna"])
    calls = []

    def decide(host, token, prompt, *rest):
        calls.append(prompt)
        return routing.RoutingDecision(model=next(picks)), None

    monkeypatch.setattr(v2, "request_claude_routing_decision", decide)

    def turn(prompt: str) -> None:
        cli._orchestrator_prompt_route(
            {"hook_event_name": "UserPromptSubmit", "session_id": "s1", "prompt": prompt},
            agent=AGENT_CLAUDE,
            host="https://w",
            profile=None,
            use_pat=False,
            models=["system.ai.gpt-6-luna"],
            provider=None,
        )

    owner = {
        "session_id": "s1",
        "tool_input": {"subagent_type": "worker", "prompt": "Do the task."},
    }
    turn("fix the parser")  # turn 1 delegates
    assert orchestrator.pinned_pick(owner, agent=AGENT_CLAUDE)[0] == "system.ai.gpt-6-luna"
    brief = orchestrator.with_verbatim_brief(owner, agent=AGENT_CLAUDE)["tool_input"]["prompt"]
    assert brief.startswith("fix the parser")

    turn("now explain the design")  # turn 2 gets its own route: native, so nothing carries over
    assert calls == ["fix the parser", "now explain the design"]
    assert orchestrator.pinned_pick(owner, agent=AGENT_CLAUDE) is None
    for tool in ("Read", "Agent"):
        assert (
            orchestrator.hook_output({**_tool(tool), "session_id": "s1"}, agent=AGENT_CLAUDE)
            is None
        )
    assert orchestrator.native_turn()
    env = session_env.effective_environment(agent=AGENT_CLAUDE)
    assert env["ENABLE_SMART_ROUTER_ORCHESTRATOR"] == "1"

    turn("add a test for it")  # turn 3 routes again and resumes the native turn's pause
    assert len(calls) == 3
    assert not orchestrator.native_turn()
    env = session_env.effective_environment(agent=AGENT_CLAUDE)
    assert env["ENABLE_SMART_ROUTER_ORCHESTRATOR"] == "1"
    brief = orchestrator.with_verbatim_brief(owner, agent=AGENT_CLAUDE)["tool_input"]["prompt"]
    assert brief.startswith("add a test for it") and "fix the parser" not in brief
    assert capsys.readouterr().out.count("additionalContext") == 2


def test_a_user_disable_after_a_native_turn_keeps_orchestration_off(monkeypatch):
    _feature_on(monkeypatch)
    _priced_root(monkeypatch, AGENT_CLAUDE)
    native = {"hook_event_name": "UserPromptSubmit", "session_id": "s2", "prompt": "explain X"}
    opus = "databricks-claude-opus-5-5"
    assert orchestrator.prompt_route_output(native, opus, "", agent=AGENT_CLAUDE) is None
    assert orchestrator.native_turn()
    # The user turns the orchestrator off mid-session, after the native turn.
    current = session_env._read_with_retry(session_env.session_env_path())
    session_env.set_session_environment({**current, "ENABLE_SMART_ROUTER_ORCHESTRATOR": "0"})
    # The next prompt's router pick would delegate; orchestration stays off.
    later = {**native, "prompt": "now fix Y"}
    luna = "system.ai.gpt-6-luna"
    assert orchestrator.prompt_route_output(later, luna, "", agent=AGENT_CLAUDE) is None
    env = session_env.effective_environment(agent=AGENT_CLAUDE)
    assert env["ENABLE_SMART_ROUTER_ORCHESTRATOR"] == "0"
    owner = {
        "session_id": "s2",
        "tool_input": {"subagent_type": "worker", "prompt": "Do the task."},
    }
    assert orchestrator.pinned_pick(owner, agent=AGENT_CLAUDE) is None
    for tool in ("Read", "Agent"):
        assert (
            orchestrator.hook_output({**_tool(tool), "session_id": "s2"}, agent=AGENT_CLAUDE)
            is None
        )
    assert not orchestrator.native_turn()


def _delegating_turn(monkeypatch, agent: str) -> None:
    _feature_on(monkeypatch)
    _priced_root(monkeypatch, agent)
    orchestrator.prompt_route_output(_prompt_payload(), "system.ai.gpt-6-luna", "", agent=agent)


@pytest.mark.parametrize(
    ("agent", "spawn", "work", "role"),
    [
        (AGENT_CLAUDE, "Agent", "Read", {"subagent_type": "worker"}),
        (AGENT_CODEX, "spawn_agent", "exec_command", {"agent_type": "worker"}),
    ],
)
def test_dispatch_is_first_on_a_delegating_turn_without_refusing_tools(
    monkeypatch, agent, spawn, work, role
):
    _delegating_turn(monkeypatch, agent)
    # The root's own tools always run: no orchestrator hook gates or records them.
    assert orchestrator.hook_output(_tool(work), agent=agent) is None
    owner = {**role, "prompt": "Do the task.", "message": "Do the task."}
    assert orchestrator.hook_output(_tool(spawn, tool_input=owner), agent=agent) is None
    assert orchestrator.hook_output(_tool(work), agent=agent) is None
    assert "denied" not in orchestrator.FAST_DISPATCH_GUIDANCE
    # The root may always write the task's required output artifact.
    out = "Write" if agent == AGENT_CLAUDE else "apply_patch"
    assert orchestrator.hook_output(_tool(out), agent=agent) is None
    # No per-tool-call orchestrator hook is installed, so a root tool call starts no process.
    doc: dict = {}
    orchestrator.sync_hooks(doc, agent=agent)
    assert "PreToolUse" not in doc.get("hooks", {})
    context = orchestrator.active_context(agent)
    assert orchestrator.FAST_DISPATCH_GUIDANCE in context
    assert orchestrator.THIN_ROOT_GUIDANCE in context


@pytest.mark.parametrize(
    ("agent", "spawn", "field"),
    [(AGENT_CLAUDE, "Agent", "prompt"), (AGENT_CODEX, "spawn_agent", "message")],
)
def test_briefs_are_never_refused_and_relay_losslessly(monkeypatch, agent, spawn, field):
    _delegating_turn(monkeypatch, agent)
    long = {"agent_type": "worker", "subagent_type": "worker", field: "x" * 2000}
    assert orchestrator.hook_output(_tool(spawn, tool_input=long), agent=agent) is None
    context = orchestrator.active_context(agent)
    assert orchestrator.TERSE_ROOT_GUIDANCE in context
    for text in (context, orchestrator.PROMPT_DELEGATE_CONTEXT[agent]):
        assert "two sentences" not in text and "five lines" not in text
        assert "rather than a file" not in text
    assert "in full" in orchestrator.PROMPT_DELEGATE_CONTEXT[agent]


@pytest.mark.parametrize("agent", [AGENT_CLAUDE, AGENT_CODEX])
def test_explorers_are_offered_only_cheap_models(monkeypatch, agent):
    _delegating_turn(monkeypatch, agent)
    explorer = {"session_id": "s1", "tool_input": {"agent_type": "explorer", "message": "find X"}}
    # Luna and glm-5-3-flash blend under 20% of the session model; the pricier
    # menu entries and any unpriced model drop out.
    kept = ["system.ai.gpt-6-luna", "system.ai.glm-5-3-flash"]
    assert orchestrator.explorer_route_models(explorer, _CLAUDE_MENU, agent=agent) == kept
    # A filter that would leave nothing keeps the full menu and logs the fallback.
    unpriced = ["databricks-claude-opus-5-5"]
    assert orchestrator.explorer_route_models(explorer, unpriced, agent=agent) == unpriced
    log = session_env.session_env_path().parent / orchestrator.EXPLORER_FILTER_LOG
    last = log.read_text(encoding="utf-8").splitlines()[-1]
    assert '"fallback_full_menu": true' in last
    # Owners and reviewers keep the router's full menu.
    for role in ("worker", "reviewer"):
        spawn = {"session_id": "s1", "tool_input": {"agent_type": role, "message": "x"}}
        assert orchestrator.explorer_route_models(spawn, _CLAUDE_MENU, agent=agent) == _CLAUDE_MENU


def test_untyped_codex_spawns_route_and_expensive_reviews_run_natively(monkeypatch):
    from ucode.smart_routing import codex_routing, routing

    _delegating_turn(monkeypatch, AGENT_CODEX)
    context = orchestrator.active_context(AGENT_CODEX)
    assert 'agent_type "reviewer"' in context
    # An untyped spawn is never refused; it routes like a worker.
    untyped = _tool("spawn_agent", tool_input={"message": "review the PR"})
    assert orchestrator.hook_output(untyped, agent=AGENT_CODEX) is None
    reviewer = {"agent_type": "reviewer", "message": "review the PR"}
    payload = {"session_id": "s1", "tool_input": reviewer}
    # A reviewer pick at the session model's own rate buys a second copy of the root.
    assert (
        orchestrator.selective_decline(payload, "databricks-claude-opus-5-5", agent=AGENT_CODEX)
        == orchestrator.SELECTIVE_DECLINE_REASON
    )
    # The decline leaves the turn untouched: the root's work and any later spawn run ungated.
    assert orchestrator.hook_output(_tool("exec_command"), agent=AGENT_CODEX) is None
    for later in (reviewer, {"agent_type": "worker", "message": "separate user request"}):
        spawn = _tool("spawn_agent", tool_input=later)
        assert orchestrator.hook_output(spawn, agent=AGENT_CODEX) is None
    cheap = {"session_id": "s1", "tool_input": reviewer}
    assert orchestrator.selective_decline(cheap, "system.ai.gpt-6-luna", agent=AGENT_CODEX) is None
    worker = {"session_id": "s1", "tool_input": {"agent_type": "worker", "message": "fix"}}
    assert (
        orchestrator.selective_decline(worker, "databricks-claude-opus-5-5", agent=AGENT_CODEX)
        is None
    )
    # Codex routing refuses the spawn the same way.
    routed = {"hookSpecificOutput": {"updatedInput": {"model": "databricks-claude-opus-5-5"}}}
    monkeypatch.setattr(routing, "route_spawn_tool", lambda *args, **kwargs: routed)
    spawn = {"session_id": "s1", "tool_name": "spawn_agent", "tool_input": reviewer}
    output = codex_routing.route_pre_tool_use(
        spawn, workspace="https://w", token="t", available_models=["databricks-claude-opus-5-5"]
    )
    assert output["hookSpecificOutput"]["permissionDecision"] == "deny"


@pytest.mark.parametrize(("agent", "field"), [(AGENT_CLAUDE, "prompt"), (AGENT_CODEX, "message")])
def test_orchestrator_off_disables_every_path_and_resets_the_turn(monkeypatch, agent, field):
    import json

    _delegating_turn(monkeypatch, agent)
    marker = orchestrator._delegation_marker({"session_id": "s1"})
    assert json.loads(marker.read_text())["delegate"] is True
    # The user turns the orchestrator off mid-turn: every orchestrated path stands down at once.
    current = session_env._read_with_retry(session_env.session_env_path())
    session_env.set_session_environment({**current, "ENABLE_SMART_ROUTER_ORCHESTRATOR": "0"})
    reviewer = {"session_id": "s1", "tool_input": {"agent_type": "reviewer", field: "review it"}}
    expensive = "databricks-claude-opus-5-5" if agent == AGENT_CLAUDE else "system.ai.gpt-6-1-sol"
    assert orchestrator.selective_decline(reviewer, expensive, agent=agent) is None
    owner = {"session_id": "s1", "tool_input": {"subagent_type": "worker", field: "Own it."}}
    assert orchestrator.with_verbatim_brief(owner, agent=agent) is owner
    assert orchestrator.pinned_pick(owner, agent=agent) is None
    for tool in ("Read", "exec_command", "Agent", "spawn_agent"):
        assert orchestrator.hook_output({**_tool(tool), "session_id": "s1"}, agent=agent) is None
    # The next prompt resets the turn even though routing is off, so nothing stale survives.
    assert (
        orchestrator.prompt_route_output(_prompt_payload(), "system.ai.gpt-6-luna", "", agent=agent)
        is None
    )
    assert not marker.exists()
    assert not orchestrator._session_file({"session_id": "s1"}, "task").exists()
    assert not orchestrator._session_file({"session_id": "s1"}, "pick").exists()


def test_native_turn_leaves_spawns_untouched(monkeypatch):
    _feature_on(monkeypatch)
    _priced_root(monkeypatch, AGENT_CLAUDE)
    opus = "databricks-claude-opus-5-5"
    orchestrator.prompt_route_output(_prompt_payload(), opus, "", agent=AGENT_CLAUDE)
    reviewer = {"session_id": "s1", "tool_input": {"subagent_type": "reviewer", "prompt": "review"}}
    assert orchestrator.selective_decline(reviewer, opus, agent=AGENT_CLAUDE) is None
    assert orchestrator.with_verbatim_brief(reviewer, agent=AGENT_CLAUDE) is reviewer
    explorer = {"session_id": "s1", "tool_input": {"agent_type": "explorer", "prompt": "find X"}}
    assert (
        orchestrator.explorer_route_models(explorer, _CLAUDE_MENU, agent=AGENT_CLAUDE)
        == _CLAUDE_MENU
    )


def test_task_notification_continues_the_turn_without_rerouting(monkeypatch):
    import json

    _delegating_turn(monkeypatch, AGENT_CLAUDE)
    marker = orchestrator._delegation_marker({"session_id": "s1"})
    before = marker.read_text()
    orchestrator.note_spawn({"session_id": "s1", "tool_use_id": "toolu_owner1"}, agent=AGENT_CLAUDE)
    envelope = (
        "<task-notification>\n<task-id>a1</task-id>\n<tool-use-id>{}</tool-use-id>\n"
        "<output-file>/tmp/x.output</output-file>\n<status>completed</status>\n</task-notification>"
    )
    notice = {**_prompt_payload(), "prompt": envelope.format("toolu_owner1")}
    assert orchestrator.synthetic_prompt(notice)
    # A user cannot trigger the skip: unknown spawn ids, partial or embedded envelopes are requests.
    assert not orchestrator.synthetic_prompt(
        {**notice, "prompt": envelope.format("toolu_typed_by_user")}
    )
    assert not orchestrator.synthetic_prompt({**notice, "prompt": "<task-notification> explain"})
    assert not orchestrator.synthetic_prompt(
        {**notice, "prompt": "see " + envelope.format("toolu_owner1")}
    )
    assert (
        orchestrator.prompt_route_output(notice, "system.ai.gpt-6-luna", "", agent=AGENT_CLAUDE)
        is None
    )
    # The delegating turn's state is untouched, so the hand-off in flight keeps its pin and count.
    assert marker.read_text() == before
    assert json.loads(before)["delegate"] is True


def test_task_notification_never_replaces_the_users_request(monkeypatch):
    _delegating_turn(monkeypatch, AGENT_CLAUDE)
    orchestrator.note_spawn({"session_id": "s1", "tool_use_id": "toolu_owner2"}, agent=AGENT_CLAUDE)
    request = {**_prompt_payload(), "hook_event_name": "UserPromptSubmit"}
    orchestrator.hook_output(request, agent=AGENT_CLAUDE)
    notice = {
        **request,
        "prompt": "<task-notification><task-id>a2</task-id><tool-use-id>toolu_owner2</tool-use-id>"
        "<status>completed</status></task-notification>",
    }
    orchestrator.hook_output(notice, agent=AGENT_CLAUDE)
    owner = {"session_id": "s1", "tool_input": {"subagent_type": "worker", "prompt": "Do it."}}
    briefed = orchestrator.with_verbatim_brief(owner, agent=AGENT_CLAUDE)
    brief = briefed["tool_input"]["prompt"]
    assert "<task-notification>" not in brief
    assert request["prompt"] in brief
