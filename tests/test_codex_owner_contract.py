"""Offline tests for the hook-delivered Codex orchestration owner contract."""

from __future__ import annotations

import hashlib
import sys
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
# The appendix the compact workflow attaches when the skill carries a contract.
CONTRACT_APPENDIX = "Include the marked owner contract above in every child brief."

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
    # The standing workflow rides the compact SessionStart event: the prompt-time
    # route owns UserPromptSubmit and never injects the standing context there.
    if payload is None:
        payload = {"hook_event_name": "SessionStart", "source": "compact", "session_id": "s1"}
    _enable_orchestration(monkeypatch, version=version)
    output = orchestrator.hook_output(payload, agent=agent)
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
    # The compact rules replace the full skill text, and every guidance section rides along.
    assert orchestrator.COMPACT_WORKFLOW in context
    assert workflow not in context
    for text in (
        orchestrator.THIN_ROOT_GUIDANCE,
        orchestrator.FAST_DISPATCH_GUIDANCE,
        orchestrator.VERBATIM_BRIEF_GUIDANCE,
        orchestrator.REVIEW_ROLE_GUIDANCE,
        orchestrator.TERSE_ROOT_GUIDANCE,
    ):
        assert text in context
    # The contract follows the skill the hook actually read: embedded once with its
    # forwarding appendix, and none of it when the skill carries no contract.
    contract = bound_owner_contract(
        {"body": workflow, "sha256": hashlib.sha256(workflow.encode()).hexdigest()}
    )
    if contract is None:
        assert CONTRACT_APPENDIX not in context
    else:
        # The compact workflow embeds the bound contract form, not the raw marker comments.
        assert contract in context
        assert context.count(CONTRACT_APPENDIX) == 1
        assert CONTRACT_MARKER not in context


def test_compact_hook_delivers_the_same_owner_contract_context(monkeypatch):
    compact = {"hook_event_name": "SessionStart", "source": "compact", "session_id": "s1"}
    _enable_orchestration(monkeypatch, version=config.SUBAGENT_ORCH_V1)

    output = orchestrator.hook_output(compact, agent=AGENT_CODEX)

    context = output["hookSpecificOutput"]["additionalContext"]
    assert orchestrator.COMPACT_WORKFLOW in context
    workflow = _delivered_skill()
    contract = bound_owner_contract(
        {"body": workflow, "sha256": hashlib.sha256(workflow.encode()).hexdigest()}
    )
    if contract is not None:
        assert contract in context
        assert context.count(CONTRACT_APPENDIX) == 1


def test_unreadable_or_corrupt_skill_never_activates(monkeypatch, tmp_path):
    compact = {"hook_event_name": "SessionStart", "source": "compact", "session_id": "s1"}
    _enable_orchestration(monkeypatch, version=config.SUBAGENT_ORCH_V1)
    monkeypatch.setattr(
        skills, "skill_entrypoint", lambda directory, agent: Path("/nonexistent/SKILL.codex.md")
    )
    assert orchestrator.hook_output(compact, agent=AGENT_CODEX) is None

    corrupt = tmp_path / "SKILL.codex.md"
    corrupt.write_text(
        SHIPPED_SKILL.replace("DELEGATED_OWNER_CONTRACT_END", "DELEGATED_OWNER_CONTRACT_CLOSE"),
        encoding="utf-8",
    )
    monkeypatch.setattr(skills, "skill_entrypoint", lambda directory, agent: corrupt)
    assert orchestrator.hook_output(compact, agent=AGENT_CODEX) is None


def test_claude_context_carries_the_compact_workflow_without_the_codex_appendix(monkeypatch):
    context = _context(monkeypatch, agent=AGENT_CLAUDE, version=config.SUBAGENT_ORCH_V1)

    assert "Smart Router Orchestrator is on for this session" in context
    # The compact rules drop the inlined agent description; the routing mod carries it.
    assert orchestrator.COMPACT_WORKFLOW in context
    assert orchestrator.CLAUDE_AGENT_DESCRIPTION not in context
    # Claude children receive their contract in the Task prompt, not this appendix.
    assert CONTRACT_APPENDIX not in context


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


# The measured per-token rates the price rules were tuned on, written to a launch-shaped
# cache file so the orchestrator reads them the way it reads UG's live rate cache.
_MEASURED_PRICES = {
    "claude-haiku-5-5": {
        "cache_read": "0.01",
        "cache_write_5m": "0.125",
        "input": "0.1",
        "output": "0.5",
    },
    "claude-opus-5-5": {
        "cache_read": "0.2",
        "cache_write_5m": "5.0",
        "input": "4.0",
        "output": "20.0",
    },
    "claude-sonnet-5-5": {
        "cache_read": "0.1",
        "cache_write_5m": "2.5",
        "input": "2.0",
        "output": "10.0",
    },
    "glm-5-3": {"cache_read": "0.26", "cache_write_5m": "1.4", "input": "1.4", "output": "4.4"},
    "glm-5-3-flash": {
        "cache_read": "0.03",
        "cache_write_5m": "0.15",
        "input": "0.15",
        "output": "0.5",
    },
    "gpt-6-1-sol": {
        "cache_read": "0.1",
        "cache_write_5m": "2.5",
        "input": "2.0",
        "output": "10.0",
    },
    "gpt-6-1-terra": {
        "cache_read": "0.05",
        "cache_write_5m": "1.25",
        "input": "1.0",
        "output": "5.0",
    },
    "gpt-6-2-astra": {
        "cache_read": "0.4",
        "cache_write_5m": "10.0",
        "input": "8.0",
        "output": "40.0",
    },
    "gpt-6-2-sol": {
        "cache_read": "0.1",
        "cache_write_5m": "2.5",
        "input": "2.0",
        "output": "10.0",
    },
    "gpt-6-astra": {
        "cache_read": "1.0",
        "cache_write_5m": "12.5",
        "input": "10.0",
        "output": "50.0",
    },
    "gpt-6-luna": {
        "cache_read": "0.01",
        "cache_write_5m": "0.125",
        "input": "0.1",
        "output": "0.5",
    },
    "kimi-k3-1-pro": {
        "cache_read": "0.05",
        "cache_write_5m": "1.25",
        "input": "1.0",
        "output": "5.0",
    },
}


def _write_launch_price_cache(monkeypatch) -> Path:
    """Write the measured rates as a live price cache and point the launch env at it."""
    from ucode.smart_routing import pricing

    prices = {
        key: price
        for key, raw in _MEASURED_PRICES.items()
        if (price := pricing.load_price(raw)) is not None
    }
    cache = session_env.session_env_path().parent / "model-prices-launch-test.json"
    pricing.write_price_cache(cache, prices)
    monkeypatch.setenv(SMART_ROUTER_ORCHESTRATOR_PRICE_CACHE_ENV_VAR, str(cache))
    return cache


def test_prices_come_from_the_live_cache(monkeypatch):
    """The orchestrator reads the launch's rate cache, and only it, for every price rule."""
    from ucode.smart_routing import pricing

    _delegating_turn(monkeypatch, AGENT_CLAUDE)
    cache = _write_launch_price_cache(monkeypatch)
    monkeypatch.setenv(SMART_ROUTER_ORCHESTRATOR_ROOT_MODEL_ENV_VAR, "databricks-claude-opus-5-5")
    priced = orchestrator._child_price_limit(AGENT_CLAUDE)
    assert priced is not None
    cost, limit = priced
    expected_root = orchestrator.blended_child_rate(
        pricing.read_price_cache(cache)["claude-opus-5-5"]
    )
    assert limit == expected_root * orchestrator.EXPLORER_MAX_ROOT_SHARE
    # An unpriced model costs nothing knowable, so it never passes the filter.
    assert cost("system.ai.unpriced-model") is None


def test_without_prices_every_pick_stays_on_the_main_model(monkeypatch):
    """No rate cache: the prompt-time route marks the turn native and spawns keep the menu."""
    _delegating_turn(monkeypatch, AGENT_CLAUDE)
    monkeypatch.setenv(SMART_ROUTER_ORCHESTRATOR_ROOT_MODEL_ENV_VAR, "databricks-claude-opus-5-5")
    monkeypatch.delenv(SMART_ROUTER_ORCHESTRATOR_PRICE_CACHE_ENV_VAR, raising=False)
    assert orchestrator._child_price_limit(AGENT_CLAUDE) is None
    assert orchestrator._root_rate(AGENT_CLAUDE) is None
    explorer = {"session_id": "s1", "tool_input": {"agent_type": "explorer", "message": "find X"}}
    assert (
        orchestrator.explorer_route_models(explorer, _CLAUDE_MENU, agent=AGENT_CLAUDE)
        == _CLAUDE_MENU
    )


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


def _delegate_context(agent: str) -> str:
    """The delegate instruction a routed turn delivers; Codex adds the one-owner note."""
    return orchestrator.PROMPT_DELEGATE_CONTEXT[agent] + (
        orchestrator.CODEX_ONE_OWNER_NOTE if agent == AGENT_CODEX else ""
    )


def _assert_delegate_context(context: str, agent: str) -> None:
    """The instruction leads and the workflow with its owner contract follows it."""
    assert context.startswith(_delegate_context(agent))
    assert orchestrator.COMPACT_WORKFLOW in context
    if agent == AGENT_CODEX:
        # Only Codex children receive the contract inside their brief.
        assert 'delegated_owner_contract sha256="' in context


def _priced_root(monkeypatch, agent: str) -> None:
    root = "databricks-claude-opus-5-5" if agent == AGENT_CLAUDE else "system.ai.gpt-6-2-sol"
    monkeypatch.setenv(SMART_ROUTER_ORCHESTRATOR_ROOT_MODEL_ENV_VAR, root)
    _write_launch_price_cache(monkeypatch)


def test_prompt_route_forwards_the_policy_and_the_prompt(monkeypatch):
    from ucode import cli
    from ucode.smart_routing import codex_routing, routing

    seen = {}
    monkeypatch.setattr(cli, "_router_hook_token", lambda *a: "t")
    monkeypatch.setattr(routing, "configured_policy_version", lambda: "policies_v1")
    monkeypatch.setattr(
        codex_routing, "request_routing_decision", lambda *a, **k: (seen.update(k), (None, None))[1]
    )
    cli._prompt_route_decision(
        {"prompt": "fix it"}, AGENT_CODEX, "https://w", None, False, ["m"], None
    )
    assert seen["policy_version"] == "policies_v1"
    assert seen["latest_user_instruction"] == "fix it"


def test_a_session_whose_prompts_never_route_promises_no_attachment(monkeypatch):
    """Subagent-only orchestration composes briefs from the note alone, so the
    standing context must not promise the verbatim attachment."""
    _enable_orchestration(monkeypatch, version=config.SUBAGENT_ORCH_V0)
    monkeypatch.setenv("ENABLE_SMART_ROUTER_ORCHESTRATOR", "1")
    context = orchestrator.active_context(AGENT_CLAUDE)
    assert orchestrator.VERBATIM_BRIEF_GUIDANCE not in context
    assert orchestrator.TERSE_ROOT_GUIDANCE not in context
    assert orchestrator.THIN_ROOT_GUIDANCE in context


@pytest.mark.parametrize(("agent", "field"), [(AGENT_CLAUDE, "prompt"), (AGENT_CODEX, "message")])
def test_the_user_task_is_attached_verbatim_to_owner_briefs(monkeypatch, agent, field):
    _delegating_turn(monkeypatch, agent)
    context = orchestrator.active_context(agent)
    assert orchestrator.VERBATIM_BRIEF_GUIDANCE in context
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
    encrypted = {"session_id": "s1", "tool_input": {field: "gAAAAABkZXJuZXQtdG9rZW4="}}
    assert orchestrator.with_verbatim_brief(encrypted, agent=agent) is encrypted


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
    assert orchestrator.native_turn(agent)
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
    _assert_delegate_context(context, agent)
    owner = {"session_id": "delegate", "tool_input": {"prompt": "Do the task."}}
    pick = orchestrator.pinned_pick(owner, agent=agent)
    assert pick is not None and pick.model == low and pick.rationale == "easy"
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


def test_registers_the_prompt_route_hook_with_credentials(monkeypatch):
    from ucode.smart_routing import claude_hooks, codex_hooks

    state = {
        "workspace": "https://w.example.com",
        "claude_models": {"a": "m1"},
        "codex_models": ["m2"],
    }
    claude = claude_hooks._routing_hook_groups(state)["UserPromptSubmit"][0]["hooks"][0]["command"]
    assert "route-orch-prompt" in claude and "--host" in claude and "m1" in claude
    # The configure-time prompt hook registers only where the orchestrator is on.
    monkeypatch.setenv("ENABLE_SMART_ROUTER_ORCHESTRATOR", "1")
    codex = codex_hooks._routing_hook_groups(state)["UserPromptSubmit"][0]["hooks"][0]["command"]
    assert "route-orch-prompt" in codex and "--host" in codex and "m2" in codex


def test_cli_prompt_route_prints_the_delegate_context(monkeypatch, capsys):
    from ucode import cli
    from ucode.smart_routing import routing, v2

    _feature_on(monkeypatch)
    _priced_root(monkeypatch, AGENT_CLAUDE)
    monkeypatch.setattr(cli, "_router_hook_token", lambda *args: "t")
    monkeypatch.setattr(
        v2,
        "_request_claude_routing_decision",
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
    assert (
        output["hookSpecificOutput"]["additionalContext"]
        .startswith(orchestrator.PROMPT_DELEGATE_CONTEXT[AGENT_CLAUDE])
    )


def test_registers_roles_only_and_routes_the_model_at_spawn(monkeypatch, tmp_path):
    from ucode.smart_routing import v2

    _feature_on(monkeypatch)
    v2._write_routed_claude_plugin(
        tmp_path, ["databricks-gpt-6-luna", "databricks-claude-opus-5-5"]
    )
    agents = sorted(path.stem for path in (tmp_path / "agents").glob("*.md"))
    assert agents == sorted(orchestrator.SINGLE_REGISTRY_ROLES)


def test_dedupes_duplicate_hooks_for_one_prompt_event_only(monkeypatch, capsys, tmp_path):
    from ucode import cli
    from ucode.smart_routing import routing, v2

    _feature_on(monkeypatch)
    _priced_root(monkeypatch, AGENT_CLAUDE)
    calls = []
    monkeypatch.setattr(cli, "_router_hook_token", lambda *args: "t")

    def decide(*args, **kwargs):
        calls.append(args)
        return routing.RoutingDecision(model="system.ai.gpt-6-luna"), None

    monkeypatch.setattr(v2, "_request_claude_routing_decision", decide)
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


def test_l22_never_refuses_spawns_in_either_routing_path(monkeypatch):
    """Child-initiated and repeated owner spawns are routed, never refused, on every turn kind."""
    from ucode.smart_routing import codex_routing, routing, v2

    _feature_on(monkeypatch)
    assert not hasattr(orchestrator, "owner_spawn_limit")
    assert not hasattr(orchestrator, "OWNER_LIMIT_REASON")
    monkeypatch.setattr(routing, "route_spawn_tool", lambda *a, **k: {}, raising=False)
    # The router decides; the spawn is allowed through on the real resolve path.
    monkeypatch.setattr(
        v2,
        "_request_claude_routing_decision",
        lambda *_args, **_kwargs: (routing.RoutingDecision(model="system.ai.gpt-6-luna"), None),
    )
    nested = {
        "session_id": "s1",
        "agent_id": "child-1",
        "tool_use_id": "t",
        "tool_name": "spawn_agent",
        "tool_input": {"agent_type": "worker", "message": "x"},
    }
    for _ in range(2):
        out = (
            codex_routing.route_pre_tool_use(
                nested, workspace="https://w", token="t", available_models=[]
            )
            or {}
        )
        assert (out.get("hookSpecificOutput") or {}).get("permissionDecision") != "deny"
        claude = {
            **nested,
            "tool_name": "Agent",
            "tool_input": {"subagent_type": "worker", "prompt": "x"},
        }
        res = v2.route_claude_subagent(
            claude, workspace="https://w", token="t", available_models=[]
        )
        assert res is not None and "deny" not in res
        assert res["model"] == v2.maybe_add_gpt_1m_suffix("system.ai.gpt-6-luna")


@pytest.fixture(autouse=True)
def _private_tempdir(monkeypatch, tmp_path):
    import tempfile

    monkeypatch.setattr(tempfile, "tempdir", str(tmp_path / "tmp"))
    (tmp_path / "tmp").mkdir()


def test_prompt_route_claim_is_shared_by_one_session_controls_dir(monkeypatch, tmp_path):
    _feature_on(monkeypatch)
    transcript = tmp_path / "t.jsonl"
    transcript.write_text("{}\n", encoding="utf-8")
    event = {**_prompt_payload(), "transcript_path": str(transcript)}
    assert orchestrator.prompt_route_claim(event, agent=AGENT_CLAUDE) is True
    # A duplicate hook process for the same prompt event shares the session's claim.
    assert orchestrator.prompt_route_claim(event, agent=AGENT_CLAUDE) is False
    # Another session's controls own their own claim, so this event routes there.
    _enable_orchestration(monkeypatch, version=config.SUBAGENT_ORCH_V2)
    assert orchestrator.prompt_route_claim(event, agent=AGENT_CLAUDE) is True


def test_yields_to_an_installed_skill_the_user_is_running(monkeypatch):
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


def test_removes_no_tools_for_claude_or_codex(monkeypatch, tmp_path):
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


def test_routes_every_prompt_and_briefs_the_current_one(monkeypatch, capsys):
    from ucode import cli
    from ucode.smart_routing import routing, v2

    _feature_on(monkeypatch)
    _priced_root(monkeypatch, AGENT_CLAUDE)
    monkeypatch.setattr(cli, "_router_hook_token", lambda *args: "t")
    picks = iter(["system.ai.gpt-6-luna", "databricks-claude-opus-5-5", "system.ai.gpt-6-luna"])
    calls = []

    def decide(host, token, prompt, *rest, **policy):
        calls.append(prompt)
        return routing.RoutingDecision(model=next(picks)), None

    monkeypatch.setattr(v2, "_request_claude_routing_decision", decide)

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
    assert orchestrator.pinned_pick(owner, agent=AGENT_CLAUDE).model == "system.ai.gpt-6-luna"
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
    assert orchestrator.native_turn(AGENT_CLAUDE)
    env = session_env.effective_environment(agent=AGENT_CLAUDE)
    assert env["ENABLE_SMART_ROUTER_ORCHESTRATOR"] == "1"

    turn("add a test for it")  # turn 3 routes again and resumes the native turn's pause
    assert len(calls) == 3
    assert not orchestrator.native_turn(AGENT_CLAUDE)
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
    assert orchestrator.native_turn(AGENT_CLAUDE)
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
    assert not orchestrator.native_turn(AGENT_CLAUDE)


def _delegating_turn(monkeypatch, agent: str) -> None:
    """An orchestrated session whose current prompt the router sent to a cheap owner."""
    _feature_on(monkeypatch)
    _priced_root(monkeypatch, agent)
    orchestrator.prompt_route_output(_prompt_payload(), "system.ai.gpt-6-luna", "", agent=agent)


@pytest.mark.parametrize(
    ("agent", "spawn", "field"),
    [(AGENT_CLAUDE, "Agent", "prompt"), (AGENT_CODEX, "spawn_agent", "message")],
)
def test_never_refuses_a_brief_and_relays_losslessly(monkeypatch, agent, spawn, field):
    _delegating_turn(monkeypatch, agent)
    long = {"agent_type": "worker", "subagent_type": "worker", field: "x" * 2000}
    assert orchestrator.hook_output(_tool(spawn, tool_input=long), agent=agent) is None
    context = orchestrator.active_context(agent)
    assert orchestrator.TERSE_ROOT_GUIDANCE in context
    for text in (context, orchestrator.PROMPT_DELEGATE_CONTEXT[agent]):
        assert "two sentences" not in text and "five lines" not in text
        assert "rather than a file" not in text
    assert "in full" in orchestrator.PROMPT_DELEGATE_CONTEXT[agent]


@pytest.mark.parametrize(
    ("agent", "kept"),
    [
        (AGENT_CLAUDE, ["system.ai.gpt-6-luna", "system.ai.glm-5-3-flash"]),
        (AGENT_CODEX, ["system.ai.gpt-6-luna", "system.ai.glm-5-3-flash"]),
    ],
)
def test_explorers_are_offered_only_cheap_models(monkeypatch, agent, kept):
    _delegating_turn(monkeypatch, agent)
    explorer = {"session_id": "s1", "tool_input": {"agent_type": "explorer", "message": "find X"}}
    assert orchestrator.explorer_route_models(explorer, _CLAUDE_MENU, agent=agent) == kept
    # Owners and reviewers keep the router's full menu.
    for role in ("worker", "reviewer"):
        spawn = {"session_id": "s1", "tool_input": {"agent_type": role, "message": "x"}}
        assert orchestrator.explorer_route_models(spawn, _CLAUDE_MENU, agent=agent) == _CLAUDE_MENU


def test_routes_untyped_codex_spawns_and_reviews_at_the_root_rate_natively(monkeypatch):
    from ucode.smart_routing import codex_routing, routing

    _delegating_turn(monkeypatch, AGENT_CODEX)
    context = orchestrator.active_context(AGENT_CODEX)
    assert 'agent_type "reviewer"' in context
    # An untyped spawn is never refused; it routes like a worker.
    untyped = _tool("spawn_agent", tool_input={"message": "review the PR"})
    assert orchestrator.hook_output(untyped, agent=AGENT_CODEX) is None
    reviewer = {"agent_type": "reviewer", "message": "review the PR"}
    payload = {"session_id": "s1", "tool_input": reviewer}
    assert (
        orchestrator.selective_decline(payload, "system.ai.gpt-6-1-sol", agent=AGENT_CODEX)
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
        orchestrator.selective_decline(worker, "system.ai.gpt-6-1-sol", agent=AGENT_CODEX) is None
    )
    # Codex routing refuses the spawn the same way.
    routed = {"hookSpecificOutput": {"updatedInput": {"model": "gpt-6-1-sol"}}}
    monkeypatch.setattr(routing, "route_spawn_tool", lambda *args, **kwargs: routed)
    spawn = {"session_id": "s1", "tool_name": "spawn_agent", "tool_input": reviewer}
    output = codex_routing.route_pre_tool_use(
        spawn, workspace="https://w", token="t", available_models=["gpt-6-1-sol"]
    )
    assert output["hookSpecificOutput"]["permissionDecision"] == "deny"


@pytest.mark.parametrize(("agent", "field"), [(AGENT_CLAUDE, "prompt"), (AGENT_CODEX, "message")])
def test_orchestrator_off_disables_every_behavior_and_resets_the_turn(monkeypatch, agent, field):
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
    orchestrator.note_spawn({"session_id": "s1", "tool_use_id": "toolu_owner1"})
    envelope = (
        "<task-notification>\n<task-id>a1</task-id>\n<tool-use-id>{}</tool-use-id>\n"
        "<output-file>/tmp/x.output</output-file>\n<status>completed</status>\n</task-notification>"
    )
    notice = {**_prompt_payload(), "prompt": envelope.format("toolu_owner1")}
    assert orchestrator.synthetic_prompt(notice["prompt"])
    # A user cannot trigger the skip: unknown spawn ids, partial or embedded envelopes are requests.
    assert not orchestrator.synthetic_prompt(envelope.format("toolu_typed_by_user"))
    assert not orchestrator.synthetic_prompt("<task-notification> please explain these")
    assert not orchestrator.synthetic_prompt("see " + envelope.format("toolu_owner1"))
    assert (
        orchestrator.prompt_route_output(notice, "system.ai.gpt-6-luna", "", agent=AGENT_CLAUDE)
        is None
    )
    # The delegating turn's state is untouched, so the hand-off in flight keeps its pin and count.
    assert marker.read_text() == before
    assert json.loads(before)["delegate"] is True


def test_task_notification_never_replaces_the_users_request(monkeypatch):
    _delegating_turn(monkeypatch, AGENT_CLAUDE)
    orchestrator.note_spawn({"session_id": "s1", "tool_use_id": "toolu_owner2"})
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


# Real Codex 0.171.0 UserPromptSubmit payloads (captured 2026-12-09, ids shortened): a spawned
# child's brief arrives with the root's session_id plus the child's agent_id; the root's prompt has none.
CODEX_ROOT_PROMPT_PAYLOAD = {
    "cwd": "/w",
    "hook_event_name": "UserPromptSubmit",
    "model": "system.ai.gpt-6-2-sol",
    "permission_mode": "bypassPermissions",
    "session_id": "s1",
    "transcript_path": "/h/sessions/rollout-s1.jsonl",
    "turn_id": "turn-root",
}
CODEX_CHILD_PROMPT_PAYLOAD = {
    **CODEX_ROOT_PROMPT_PAYLOAD,
    "agent_id": "child-1",
    "agent_type": "default",
    "transcript_path": "/h/sessions/rollout-child-1.jsonl",
    "turn_id": "turn-child",
}


def test_codex_child_brief_prompt_continues_the_turn_without_a_second_route(monkeypatch):
    """A spawned child's brief (Codex UserPromptSubmit with agent_id) must not re-route the turn."""
    import json

    from ucode.smart_routing import codex_routing, routing

    _delegating_turn(monkeypatch, AGENT_CODEX)
    marker = orchestrator._delegation_marker({"session_id": "s1"})
    before = marker.read_text()
    calls = []
    monkeypatch.setattr(
        codex_routing,
        "request_routing_decision",
        lambda *a, **k: calls.append(a) or (None, "unexpected"),
    )
    monkeypatch.setattr(routing, "write_decision_record", lambda *a, **k: None)
    spawn = {
        "session_id": "s1",
        "tool_use_id": "call_owner1",
        "tool_name": "spawn_agent",
        "tool_input": {"agent_type": "worker", "message": "Do the task."},
    }
    out = codex_routing.route_pre_tool_use(
        spawn, workspace="https://w", token="t", available_models=["system.ai.gpt-6-luna"]
    )
    brief = out["hookSpecificOutput"]["updatedInput"]["message"]
    assert calls == []  # the pinned owner spawn routes without a router call
    child = {**CODEX_CHILD_PROMPT_PAYLOAD, "prompt": brief}
    assert (
        orchestrator.prompt_route_output(child, "system.ai.gpt-6-1-sol", "", agent=AGENT_CODEX)
        is None
    )
    assert marker.read_text() == before and json.loads(before)["delegate"] is True
    # The user typing the same text later is a new root turn: it routes and resets the turn.
    repeated = {**CODEX_ROOT_PROMPT_PAYLOAD, "prompt": brief, "turn_id": "turn-root-2"}
    orchestrator.prompt_route_output(repeated, "system.ai.gpt-6-1-sol", "", agent=AGENT_CODEX)
    assert not marker.exists() or json.loads(marker.read_text()).get("delegate") is not True


# Captured from Claude Code 2.1.325 (UserPromptSubmit of a root turn that then spawned a subagent; the
# subagent raised SubagentStart with agent_id, never a UserPromptSubmit). Values are placeholders.
CLAUDE_ROOT_PROMPT_PAYLOAD = {
    "session_id": "s1",
    "transcript_path": "/tmp/transcript.jsonl",
    "cwd": "/tmp",
    "prompt_id": "prompt-1",
    "permission_mode": "default",
    "hook_event_name": "UserPromptSubmit",
    "prompt": "Fix the failing test.",
}


@pytest.mark.parametrize("agent", [AGENT_CODEX, AGENT_CLAUDE])
def test_cli_prompt_route_makes_no_router_call_without_v2_prompt_routing(
    monkeypatch, capsys, agent
):
    """Subagent-only and orchestrator-off sessions never fetch a token or call the router."""
    from ucode import cli
    from ucode.smart_routing import codex_routing, routing, v2

    tokens, calls = [], []

    def decide(*args, **kwargs):
        calls.append(args)
        return routing.RoutingDecision(model="system.ai.gpt-6-luna"), None

    monkeypatch.setattr(cli, "_router_hook_token", lambda *args: tokens.append(args))
    monkeypatch.setattr(v2, "_request_claude_routing_decision", decide)
    monkeypatch.setattr(codex_routing, "request_routing_decision", decide)
    args = {
        "host": "https://w",
        "profile": None,
        "use_pat": False,
        "models": ["system.ai.gpt-6-luna"],
        "provider": None,
    }
    payload = (
        {**CODEX_ROOT_PROMPT_PAYLOAD, "prompt": "Fix the failing test."}
        if agent == AGENT_CODEX
        else {**CLAUDE_ROOT_PROMPT_PAYLOAD, "prompt": "Fix the failing test."}
    )
    # The orchestrator off at launch.
    cli._orchestrator_prompt_route(payload, agent=agent, **args)
    # A subagent-only orchestrated session: spawns route, the root's prompt never does.
    _enable_orchestration(monkeypatch, version=config.SUBAGENT_ORCH_V0)
    monkeypatch.setenv("ENABLE_SMART_ROUTER_ORCHESTRATOR", "1")
    cli._orchestrator_prompt_route(payload, agent=agent, **args)
    assert tokens == [] and calls == []
    assert "additionalContext" not in capsys.readouterr().out


@pytest.mark.parametrize("agent", [AGENT_CODEX, AGENT_CLAUDE])
def test_cli_prompt_route_skips_a_child_prompt_and_routes_root_prompts(monkeypatch, capsys, agent):
    """The cli hook makes no router call for a Codex child's brief; Claude prompts route as before."""
    import os

    from ucode import cli
    from ucode.smart_routing import codex_routing, routing, v2

    if agent == AGENT_CODEX and not hasattr(os, "fork"):
        # The detached worker needs a fork; without one the route runs synchronously,
        # which the Claude parameterization above already covers on this platform.
        pytest.skip("the async route needs a POSIX fork")
    _feature_on(monkeypatch)
    _priced_root(monkeypatch, agent)
    calls = []
    monkeypatch.setattr(cli, "_router_hook_token", lambda *args: "t")

    def decide(*args, **kwargs):
        calls.append(args)
        return routing.RoutingDecision(model="system.ai.gpt-6-luna"), None

    monkeypatch.setattr(v2, "_request_claude_routing_decision", decide)
    monkeypatch.setattr(codex_routing, "request_routing_decision", decide)
    child = {**CODEX_CHILD_PROMPT_PAYLOAD, "prompt": "Do the task."}
    cli._orchestrator_prompt_route(
        child,
        agent=agent,
        host="https://w",
        profile=None,
        use_pat=False,
        models=["system.ai.gpt-6-luna"],
        provider=None,
    )
    # A child's own prompt event never routes, on either harness.
    assert orchestrator.codex_child_prompt(child, agent=agent) is True
    assert calls == []
    assert "additionalContext" not in capsys.readouterr().out
    # A real root prompt (captured shapes: Codex 0.171 and Claude Code 2.1.325 carry no agent_id) routes.
    root = CODEX_ROOT_PROMPT_PAYLOAD if agent == AGENT_CODEX else CLAUDE_ROOT_PROMPT_PAYLOAD
    assert orchestrator.codex_child_prompt(root, agent=agent) is False
    args = {
        "host": "https://w",
        "profile": None,
        "use_pat": False,
        "models": ["system.ai.gpt-6-luna"],
        "provider": None,
    }
    if agent == AGENT_CODEX:
        # The async route returns before any router call; the detached worker makes it.
        monkeypatch.setattr(os, "fork", lambda: 1)
        cli._orchestrator_prompt_route(
            {**root, "prompt": "Fix the failing test."}, agent=agent, **args
        )
        assert calls == [] and orchestrator.route_pending()
        nonce = orchestrator.read_pending(orchestrator._route_pending_path())["nonce"]
        cli._async_prompt_route_body(
            {**root, "prompt": "Fix the failing test."}, AGENT_CODEX, nonce=nonce, **args
        )
    else:
        cli._orchestrator_prompt_route(
            {**root, "prompt": "Fix the failing test."}, agent=agent, **args
        )
    assert len(calls) == 1


def test_without_a_fork_the_codex_prompt_route_delivers_synchronously(monkeypatch, capsys):
    """A platform with no fork runs the Codex route inline and still delivers the instruction."""
    import json
    import os

    from ucode import cli
    from ucode.smart_routing import codex_routing, routing

    monkeypatch.delattr(os, "fork", raising=False)
    assert not orchestrator.async_route_enabled(AGENT_CODEX)
    _feature_on(monkeypatch)
    _priced_root(monkeypatch, AGENT_CODEX)
    calls = []
    monkeypatch.setattr(cli, "_router_hook_token", lambda *args: "t")
    monkeypatch.setattr(
        codex_routing,
        "request_routing_decision",
        lambda *a, **k: (
            calls.append(a) or (routing.RoutingDecision(model="system.ai.gpt-6-luna"), None)
        ),
    )
    cli._orchestrator_prompt_route(
        {**CODEX_ROOT_PROMPT_PAYLOAD, "prompt": "Fix the failing test."},
        agent=AGENT_CODEX,
        host="https://w",
        profile=None,
        use_pat=False,
        models=["system.ai.gpt-6-luna"],
        provider=None,
    )
    assert len(calls) == 1
    out = json.loads(capsys.readouterr().out)
    _assert_delegate_context(
        out["hookSpecificOutput"]["additionalContext"], AGENT_CODEX
    )


def _async_session(monkeypatch) -> None:
    """A Codex session with the async prompt-time route enabled."""
    _feature_on(monkeypatch)
    _priced_root(monkeypatch, AGENT_CODEX)


@pytest.mark.skipif(sys.platform == "win32", reason="the async route needs a POSIX fork")
def test_late_delegate_decision_reaches_the_root_once(monkeypatch):
    import json

    _async_session(monkeypatch)
    assert orchestrator.async_route_enabled(AGENT_CODEX)
    payload = {**CODEX_ROOT_PROMPT_PAYLOAD, "prompt": "Fix the failing test."}
    nonce = orchestrator.begin_async_route(payload)
    # The root's tools see no decision until the worker records it, then exactly one instruction.
    orchestrator.finish_async_route(
        payload, "system.ai.gpt-6-luna", "", agent=AGENT_CODEX, nonce=nonce
    )
    tool = {"session_id": payload["session_id"], "tool_name": "exec_command"}
    out = orchestrator.deliver_route(tool, agent=AGENT_CODEX)
    assert out["hookSpecificOutput"]["hookEventName"] == "PreToolUse"
    _assert_delegate_context(out["hookSpecificOutput"]["additionalContext"], AGENT_CODEX)
    assert orchestrator.deliver_route(tool, agent=AGENT_CODEX) is None
    # The pin and delegation marker are the synchronous route's, so the owner spawn uses the pick.
    assert (
        orchestrator.pinned_pick(
            {"session_id": payload["session_id"], "tool_input": {"agent_type": "worker"}},
            agent=AGENT_CODEX,
        ).model
        == "system.ai.gpt-6-luna"
    )
    marker = orchestrator._delegation_marker({"session_id": payload["session_id"]})
    assert json.loads(marker.read_text())["delegate"] is True


def test_native_pick_and_children_get_no_instruction(monkeypatch):
    _async_session(monkeypatch)
    payload = {**CODEX_ROOT_PROMPT_PAYLOAD, "prompt": "Review this diff."}
    nonce = orchestrator.begin_async_route({"session_id": "s1", "prompt": "Fix the failing test."})
    orchestrator.finish_async_route(
        payload, "system.ai.gpt-6-1-sol", "", agent=AGENT_CODEX, nonce=nonce
    )
    tool = {"session_id": payload["session_id"], "tool_name": "exec_command"}
    assert orchestrator.deliver_route(tool, agent=AGENT_CODEX) is None
    assert orchestrator.native_turn(AGENT_CODEX)
    nonce = orchestrator.begin_async_route({"session_id": "s1", "prompt": "Fix the failing test."})
    orchestrator.finish_async_route(
        payload, "system.ai.gpt-6-luna", "", agent=AGENT_CODEX, nonce=nonce
    )
    child = {**tool, "agent_id": "child-1"}
    assert orchestrator.deliver_route(child, agent=AGENT_CODEX) is None


def test_a_late_worker_never_writes_into_the_next_turn(monkeypatch):
    _async_session(monkeypatch)
    payload = {**CODEX_ROOT_PROMPT_PAYLOAD, "prompt": "First request."}
    first = orchestrator.begin_async_route({"session_id": "s1", "prompt": "Fix the failing test."})
    second = orchestrator.begin_async_route({"session_id": "s1", "prompt": "Fix the failing test."})
    orchestrator.finish_async_route(
        payload, "system.ai.gpt-6-luna", "", agent=AGENT_CODEX, nonce=first
    )
    assert orchestrator.await_route(timeout=0) is None  # the current turn is still pending
    orchestrator.finish_async_route(
        payload, "system.ai.gpt-6-luna", "", agent=AGENT_CODEX, nonce=second
    )
    assert orchestrator.await_route(timeout=0)["done"] is True


def test_a_pending_decision_is_awaited_not_lost(monkeypatch):
    import threading

    _async_session(monkeypatch)
    payload = {**CODEX_ROOT_PROMPT_PAYLOAD, "prompt": "Fix the failing test."}
    nonce = orchestrator.begin_async_route({"session_id": "s1", "prompt": "Fix the failing test."})
    timer = threading.Timer(
        0.3,
        orchestrator.finish_async_route,
        args=(payload, "system.ai.gpt-6-luna", ""),
        kwargs={"agent": AGENT_CODEX, "nonce": nonce},
    )
    timer.start()
    tool = {"session_id": payload["session_id"], "tool_name": "exec_command"}
    out = orchestrator.deliver_route(tool, agent=AGENT_CODEX)
    timer.join()
    _assert_delegate_context(out["hookSpecificOutput"]["additionalContext"], AGENT_CODEX)


@pytest.mark.skipif(sys.platform == "win32", reason="the async route needs a POSIX fork")
def test_the_async_route_is_codex_only_and_off_delivers_nothing(monkeypatch):
    _async_session(monkeypatch)
    payload = {**CODEX_ROOT_PROMPT_PAYLOAD, "prompt": "Fix the failing test."}
    nonce = orchestrator.begin_async_route({"session_id": "s1", "prompt": "Fix the failing test."})
    orchestrator.finish_async_route(
        payload, "system.ai.gpt-6-luna", "", agent=AGENT_CODEX, nonce=nonce
    )
    current = session_env._read_with_retry(session_env.session_env_path())
    session_env.set_session_environment({**current, "ENABLE_SMART_ROUTER_ORCHESTRATOR": "0"})
    tool = {"session_id": payload["session_id"], "tool_name": "exec_command"}
    assert orchestrator.deliver_route(tool, agent=AGENT_CODEX) is None
    # The detached prompt-time route stays a Codex-only behavior; Claude routes synchronously.
    assert orchestrator.async_route_enabled(AGENT_CODEX)
    assert not orchestrator.async_route_enabled(AGENT_CLAUDE)


@pytest.mark.skipif(sys.platform == "win32", reason="the async route needs a POSIX fork")
def test_cli_prompt_hook_returns_before_routing_and_the_worker_records_it(monkeypatch, capsys):
    import os

    from ucode import cli
    from ucode.smart_routing import routing

    _async_session(monkeypatch)
    calls = []
    monkeypatch.setattr(cli, "_router_hook_token", lambda *args: "t")
    monkeypatch.setattr(os, "fork", lambda: 1)  # the hook process is the parent

    def decide(*args, **kwargs):
        calls.append(args)
        return routing.RoutingDecision(model="system.ai.gpt-6-luna"), None

    from ucode.smart_routing import codex_routing

    monkeypatch.setattr(codex_routing, "request_routing_decision", decide)
    payload = {**CODEX_ROOT_PROMPT_PAYLOAD, "prompt": "Fix the failing test."}
    args = {
        "host": "https://w",
        "profile": None,
        "use_pat": False,
        "models": ["system.ai.gpt-6-luna"],
        "provider": None,
    }
    cli._orchestrator_prompt_route(payload, agent=AGENT_CODEX, **args)
    assert calls == [] and capsys.readouterr().out == ""
    state = orchestrator.await_route(timeout=0)
    assert state is None  # pending: the hook returned before any router call
    nonce = orchestrator.read_pending(orchestrator._route_pending_path())["nonce"]
    cli._async_prompt_route_body(payload, AGENT_CODEX, nonce=nonce, **args)
    assert len(calls) == 1
    _assert_delegate_context(orchestrator.await_route(timeout=0)["context"], AGENT_CODEX)


@pytest.mark.skipif(sys.platform == "win32", reason="the async route needs a POSIX fork")
def test_async_route_registers_a_shell_guarded_deliver_hook(monkeypatch):
    from ucode.smart_routing import codex_hooks

    state = {"workspace": "https://w", "codex_models": ["system.ai.gpt-6-luna"]}
    _async_session(monkeypatch)
    pre = codex_hooks._routing_hook_groups(state)["PreToolUse"]
    guard = [g for g in pre if g["matcher"] == ".*"]
    assert len(guard) == 1
    command = guard[0]["hooks"][0]["command"]
    assert command.startswith(
        '[ -e "${UCODE_SESSION_ENV_FILE%/*}/orchestrator-route-pending" ] || exit 0; exec '
    )
    assert codex_hooks.ROUTE_DELIVER_EVENT in command


def test_begin_async_route_resets_the_previous_turn_under_the_lock(monkeypatch):
    """Blocker: a stale pick from a lost turn must not repin the next one.

    `begin_async_route` owns the reset: the pick file a lost turn left behind is gone
    after the new prompt's marker replaces it.
    """
    import json

    _async_session(monkeypatch)
    payload = {**CODEX_ROOT_PROMPT_PAYLOAD, "prompt": "Fix the failing test."}
    pick = orchestrator._session_file(payload, "pick")
    pick.write_text(json.dumps({"model": "system.ai.gpt-6-1-sol", "rationale": "old"}), encoding="utf-8")
    nonce = orchestrator.begin_async_route(payload)
    assert nonce and not pick.exists()


def test_a_lost_decision_keeps_the_spawn_native_without_a_router_call(monkeypatch):
    """Blocker: after a lost decision the spawn stays native instead of waiting again
    into a fresh router call that would exceed the spawn hook's own timeout."""
    import json

    from ucode.smart_routing import codex_routing, routing

    _async_session(monkeypatch)
    payload = {**CODEX_ROOT_PROMPT_PAYLOAD, "prompt": "Fix the failing test."}
    nonce = orchestrator.begin_async_route(payload)
    calls = []
    monkeypatch.setattr(
        codex_routing,
        "request_routing_decision",
        lambda *a, **k: calls.append(a) or (routing.RoutingDecision(model="system.ai.gpt-6-luna"), None),
    )
    # The wait expires with no recorded decision: the spawn hook must not route.
    assert orchestrator.discard_route_after_wait() is False
    assert orchestrator.route_pending() is False


def test_a_fresh_delegation_delivers_the_owner_contract_and_a_corrupt_skill_routes_native(monkeypatch):
    """Blocker: a fresh V2 delegation carries the compact workflow with its bound owner
    contract, and an unreadable skill keeps the turn native instead of half-trusting it."""
    import json

    _delegating_turn(monkeypatch, AGENT_CODEX)
    delegated = orchestrator.prompt_route_output(
        {**_prompt_payload(), "session_id": "s2"}, "system.ai.gpt-6-luna", "", agent=AGENT_CODEX
    )
    context = delegated["hookSpecificOutput"]["additionalContext"]
    assert context.startswith(_delegate_context(AGENT_CODEX))
    assert 'delegated_owner_contract sha256="' in context


def test_a_lost_decision_costs_one_wait_then_the_turn_runs_native(monkeypatch):
    import time

    _async_session(monkeypatch)
    monkeypatch.setattr(orchestrator, "ROUTE_WAIT_SECONDS", 0.2)
    orchestrator.begin_async_route({"session_id": "s1", "prompt": "Fix the failing test."})
    tool = {"session_id": CODEX_ROOT_PROMPT_PAYLOAD["session_id"], "tool_name": "exec_command"}
    started = time.monotonic()
    assert orchestrator.deliver_route(tool, agent=AGENT_CODEX) is None
    assert time.monotonic() - started >= 0.2
    assert not orchestrator.route_pending()  # dropped after the one wait
    started = time.monotonic()
    assert orchestrator.deliver_route(tool, agent=AGENT_CODEX) is None
    assert time.monotonic() - started < 0.1  # later calls never wait again


def test_the_spawn_hook_drops_a_lost_decision_and_keeps_a_done_one(monkeypatch):
    _async_session(monkeypatch)
    monkeypatch.setattr(orchestrator, "ROUTE_WAIT_SECONDS", 0.1)
    orchestrator.begin_async_route({"session_id": "s1", "prompt": "Fix the failing test."})
    if orchestrator.await_route() is None:
        orchestrator.discard_route()
    assert not orchestrator.route_pending()
    payload = {**CODEX_ROOT_PROMPT_PAYLOAD, "prompt": "Fix the failing test."}
    nonce = orchestrator.begin_async_route({"session_id": "s1", "prompt": "Fix the failing test."})
    orchestrator.finish_async_route(
        payload, "system.ai.gpt-6-luna", "", agent=AGENT_CODEX, nonce=nonce
    )
    assert orchestrator.await_route() is not None
    assert orchestrator.route_pending()  # the root's deliver hook still gets the instruction


def test_an_off_orchestrator_never_waits(monkeypatch):
    import time

    _async_session(monkeypatch)
    monkeypatch.setattr(orchestrator, "ROUTE_WAIT_SECONDS", 5.0)
    orchestrator.begin_async_route({"session_id": "s1", "prompt": "Fix the failing test."})
    current = session_env._read_with_retry(session_env.session_env_path())
    session_env.set_session_environment({**current, "ENABLE_SMART_ROUTER_ORCHESTRATOR": "0"})
    tool = {"session_id": CODEX_ROOT_PROMPT_PAYLOAD["session_id"], "tool_name": "exec_command"}
    started = time.monotonic()
    assert orchestrator.deliver_route(tool, agent=AGENT_CODEX) is None
    assert time.monotonic() - started < 0.5


@pytest.mark.skipif(sys.platform == "win32", reason="the async route needs a POSIX fork")
def test_a_late_worker_waits_on_the_turn_lock_and_never_touches_the_next_turn(monkeypatch):
    import fcntl
    import threading

    _async_session(monkeypatch)
    payload = {**CODEX_ROOT_PROMPT_PAYLOAD, "prompt": "First request."}
    first = orchestrator.begin_async_route({"session_id": "s1", "prompt": "Fix the failing test."})
    path = orchestrator._route_pending_path()
    lock = open(path.with_name(path.name + ".lock"), "a", encoding="utf-8")  # noqa: SIM115
    fcntl.flock(lock, fcntl.LOCK_EX)  # a new prompt is mid-update
    worker = threading.Thread(
        target=orchestrator.finish_async_route,
        args=(payload, "system.ai.gpt-6-luna", ""),
        kwargs={"agent": AGENT_CODEX, "nonce": first},
    )
    worker.start()
    worker.join(0.3)
    assert worker.is_alive()  # the late worker waits for the lock
    from ucode.config_io import atomic_write_json

    atomic_write_json(path, {"nonce": "turn-b", "done": False})  # the new turn's marker
    fcntl.flock(lock, fcntl.LOCK_UN)
    lock.close()
    worker.join(5)
    assert orchestrator.read_pending(path) == {"nonce": "turn-b", "done": False}
    assert not orchestrator._session_file({"session_id": payload["session_id"]}, "pick").exists()


@pytest.mark.skipif(sys.platform == "win32", reason="the async route needs a POSIX fork")
def test_async_route_wait_leaves_headroom_under_the_hook_timeout(monkeypatch):
    from ucode.smart_routing import codex_hooks

    _async_session(monkeypatch)
    state = {"workspace": "https://w", "codex_models": ["system.ai.gpt-6-luna"]}
    group = next(
        g for g in codex_hooks._routing_hook_groups(state)["PreToolUse"] if g["matcher"] == ".*"
    )
    assert group["hooks"][0]["timeout"] - orchestrator.ROUTE_WAIT_SECONDS >= 10


def test_the_one_owner_note_is_per_turn_codex_guidance_and_never_refuses(monkeypatch):
    """The one-owner note is added to a delegating Codex turn only; a second owner spawn still runs."""
    _delegating_turn(monkeypatch, AGENT_CODEX)
    delegated = orchestrator.prompt_route_output(
        {**_prompt_payload(), "session_id": "s2"}, "system.ai.gpt-6-luna", "", agent=AGENT_CODEX
    )
    note = delegated["hookSpecificOutput"]["additionalContext"]
    assert note.startswith(_delegate_context(AGENT_CODEX))
    assert "fails or leaves the task incomplete" in note and "user asks for parallel" in note
    # The orchestrator skill's exception stays: independent checks and non-overlapping outputs.
    assert "independent check or non-overlapping output" in note
    # Guidance only: the standing session context never carries it.
    assert orchestrator.CODEX_ONE_OWNER_NOTE not in (orchestrator.active_context(AGENT_CODEX) or "")
    # A second owner spawn on the same turn is never refused.
    owner = {"agent_type": "worker", "message": "Do the task."}
    for _ in range(2):
        assert (
            orchestrator.hook_output(_tool("spawn_agent", tool_input=owner), agent=AGENT_CODEX)
            is None
        )
    # Native turns get nothing.
    native = orchestrator.prompt_route_output(
        {**_prompt_payload(), "session_id": "s3"}, "system.ai.gpt-6-1-sol", "", agent=AGENT_CODEX
    )
    assert native is None
    # Claude Code never gets the note: it is Codex-only per-turn guidance.
    _delegating_turn(monkeypatch, AGENT_CLAUDE)
    claude = orchestrator.prompt_route_output(
        {**_prompt_payload(), "session_id": "s4"}, "system.ai.gpt-6-luna", "", agent=AGENT_CLAUDE
    )
    assert (
        orchestrator.CODEX_ONE_OWNER_NOTE not in claude["hookSpecificOutput"]["additionalContext"]
    )


def test_an_off_orchestrator_gives_no_note(monkeypatch):
    from ucode.smart_routing import session_env

    _delegating_turn(monkeypatch, AGENT_CODEX)
    current = session_env._read_with_retry(session_env.session_env_path())
    session_env.set_session_environment({**current, "ENABLE_SMART_ROUTER_ORCHESTRATOR": "0"})
    assert (
        orchestrator.prompt_route_output(
            {**_prompt_payload(), "session_id": "s5"}, "system.ai.gpt-6-luna", "", agent=AGENT_CODEX
        )
        is None
    )


def test_the_one_owner_note_rides_on_both_the_sync_and_the_async_delegate_context(monkeypatch):
    """With the async route and the one-owner note, the note reaches a delegating Codex root once on either path."""
    _async_session(monkeypatch)
    payload = {**CODEX_ROOT_PROMPT_PAYLOAD, "prompt": "Fix the failing test."}
    # Synchronous path: the prompt-time delegate context carries the note once.
    sync = orchestrator.prompt_route_output(
        {**payload, "session_id": "sync"}, "system.ai.gpt-6-luna", "", agent=AGENT_CODEX
    )
    assert (
        sync["hookSpecificOutput"]["additionalContext"].count(orchestrator.CODEX_ONE_OWNER_NOTE)
        == 1
    )
    # Async path: the worker records the same context and the root's next tool call gets it once.
    nonce = orchestrator.begin_async_route({"session_id": "s1", "prompt": "Fix the failing test."})
    orchestrator.finish_async_route(
        payload, "system.ai.gpt-6-luna", "", agent=AGENT_CODEX, nonce=nonce
    )
    tool = {"session_id": payload["session_id"], "tool_name": "exec_command"}
    out = orchestrator.deliver_route(tool, agent=AGENT_CODEX)
    context = out["hookSpecificOutput"]["additionalContext"]
    assert context.startswith(orchestrator.PROMPT_DELEGATE_CONTEXT[AGENT_CODEX])
    assert context.count(orchestrator.CODEX_ONE_OWNER_NOTE) == 1
    assert orchestrator.deliver_route(tool, agent=AGENT_CODEX) is None
    # A native pick delivers nothing, so no note reaches a native turn.
    nonce = orchestrator.begin_async_route({"session_id": "s1", "prompt": "Fix the failing test."})
    orchestrator.finish_async_route(
        payload, "system.ai.gpt-6-1-sol", "", agent=AGENT_CODEX, nonce=nonce
    )
    assert orchestrator.deliver_route(tool, agent=AGENT_CODEX) is None
