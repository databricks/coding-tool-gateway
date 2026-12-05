"""Native event accounting; no inference or endpoint-rate requests in these tests."""

import json
import os
import time
from decimal import Decimal

import pytest

from ucode.constants import (
    ENABLE_SMART_ROUTING_SAVINGS_ENV_VAR,
)
from ucode.smart_routing import codex_savings, savings
from ucode.smart_routing.pricing import (
    ModelPrice,
    price_cache_path,
    write_price_cache,
)
from ucode.smart_routing.session_env import SESSION_ENV_VAR

MAIN = "gpt-6-astra"
CHEAP = "gpt-6-luna"
WORKSPACE = "https://workspace.example"
USAGE = {
    "inputTokens": 1_000_000,
    "cachedInputTokens": 200_000,
    "cacheWriteInputTokens": 0,
    "outputTokens": 100_000,
    "reasoningOutputTokens": 40_000,
    "totalTokens": 1_100_000,
}


class NativeEvents:
    def __init__(self, directory, *, first_prompt=False, model=MAIN, collaboration="v2"):
        self.collaboration = collaboration
        self.controls = directory / "launch" / "env.json"
        self.controls.parent.mkdir(parents=True, exist_ok=True)
        self.controls.write_text("{}")
        (self.controls.parent / "savings-spawns").mkdir(exist_ok=True)
        self.prices = price_cache_path(self.controls.parent, WORKSPACE)
        write_price_cache(
            self.prices,
            {
                MAIN: ModelPrice(input=Decimal(10), output=Decimal(20), cache_read=Decimal(5)),
                CHEAP: ModelPrice(input=Decimal(1), output=Decimal(2), cache_read=Decimal("0.5")),
            },
        )
        self.config = {
            "usage_directory": str(savings.usage_directory(directory, WORKSPACE, agent="codex")),
            "price_cache": str(self.prices),
            "first_prompt": first_prompt,
        }
        codex_savings.config_path(self.controls).write_text(json.dumps(self.config))
        self.account = codex_savings.Accounting(self.controls, self.config)
        self.open(model=model)

    def open(self, *, root="root", model=MAIN, resume=False):
        self.root = root
        self.account.tui(
            {"id": "open", "method": "thread/resume" if resume else "thread/start", "params": {}}
        )
        self.account.engine(
            {"id": "open", "result": {"model": model, "thread": {"id": root}}}, True
        )

    def start(self, thread="root", turn="turn", *, enabled=True, model=None):
        if model:
            self.account.tui(
                {"method": "turn/start", "params": {"threadId": thread, "model": model}}
            )
        self.emit("turn/started", {"threadId": thread, "turn": {"id": turn}}, enabled)

    def emit(self, method, params, enabled=True):
        message = codex_savings.Collector._event("engine", {"method": method, "params": params})
        self.account.engine(message, enabled)

    def response(
        self, thread="root", turn="turn", response="response", *, usage=USAGE, enabled=True
    ):
        self.emit(
            "rawResponse/completed",
            {"threadId": thread, "turnId": turn, "responseId": response, "usage": usage},
            enabled,
        )

    def complete(self, thread="root", turn="turn", *, status="completed"):
        self.emit("turn/completed", {"threadId": thread, "turn": {"id": turn, "status": status}})

    def spawn(
        self, child="child", model=CHEAP, *, routed=True, parent="root", call="call", receipt=True
    ):
        self.emit(
            "thread/started", {"thread": {"id": child, "parentThreadId": parent, "model": model}}
        )
        if receipt:
            self.receipt(child, model, routed=routed, parent=parent, call=call)

    def receipt(self, child="child", model=CHEAP, *, routed=True, parent="root", call="call"):
        codex_savings.record_spawn(
            {"session_id": self.root, "agent_id": parent, "tool_use_id": call},
            {"hookSpecificOutput": {"updatedInput": {"model": model}}} if routed else None,
            {SESSION_ENV_VAR: str(self.controls)},
        )
        if self.collaboration == "v2":
            item = {
                "type": "subAgentActivity",
                "kind": "started",
                "id": call,
                "agentThreadId": child,
                "model": model,
            }
        else:
            item = {
                "type": "collabAgentToolCall",
                "tool": "spawnAgent",
                "id": call,
                "senderThreadId": parent,
                "receiverThreadIds": [child],
                "model": model,
            }
        for method in ("item/started", "item/completed"):
            self.emit(method, {"threadId": parent, "item": item})

    def child_turn(self, child="child", turn="child-turn", *, usage=USAGE, enabled=True):
        self.start(child, turn, enabled=enabled)
        self.response(child, turn, response=turn, usage=usage, enabled=enabled)
        self.complete(child, turn)

    def display(self):
        self.account.publish()
        return json.loads(codex_savings.footer_path(self.controls).read_text())

    def reopen(self, *, model=MAIN, root="root"):
        self.account.close()
        self.account = codex_savings.Accounting(self.controls, self.config)
        self.open(root=root, model=model, resume=True)


@pytest.fixture(params=["v2", "legacy"])
def events(tmp_path, request):
    stream = NativeEvents(tmp_path, collaboration=request.param)
    yield stream
    stream.account.close()


def test_cached_input_is_subtracted_and_reasoning_is_not_added_twice():
    assert codex_savings.message_usage(USAGE) == {
        "input_tokens": 800_000,
        "cache_read_input_tokens": 200_000,
        "output_tokens": 100_000,
    }


def test_server_request_cannot_consume_pending_session_start(events):
    events.account.tui({"id": "open", "method": "thread/start", "params": {}})
    events.account.engine(
        {"id": "open", "method": "item/commandExecution/requestApproval", "params": {}}, True
    )
    events.account.engine(
        {"id": "open", "result": {"model": MAIN, "thread": {"id": "fresh"}}}, True
    )
    events.root = "fresh"
    events.spawn(parent="fresh")
    events.child_turn()
    assert events.display()["thread_id"] == "fresh"
    assert events.display()["savings"] == {"saved": True, "amount": "$9.90", "percent": "90%"}


@pytest.mark.parametrize("model", [MAIN, f"system.ai.{MAIN}", f"databricks-{MAIN}"])
def test_native_gpt_cache_writes_use_shared_base_rates(events, model):
    write_price_cache(
        events.prices,
        {
            MAIN: ModelPrice(
                input=Decimal(10),
                output=Decimal(20),
                cache_read=Decimal(5),
                cache_write_5m=Decimal("12.5"),
            ),
            CHEAP: ModelPrice(
                input=Decimal(1),
                output=Decimal(2),
                cache_read=Decimal("0.5"),
                cache_write_5m=Decimal("1.25"),
            ),
        },
    )
    usage = {**USAGE, "cacheWriteInputTokens": 100_000}
    events.open(model=model)
    events.start()
    events.response(usage=usage)
    events.spawn()
    events.child_turn(usage=usage)
    events.complete()
    # Writes are removed from ordinary input and priced once at the endpoint's
    # base cache-write rate. No one-hour rate is configured for these models.
    assert events.display()["savings"] == {"saved": True, "amount": "$10.13", "percent": "45%"}


@pytest.mark.parametrize(
    "model", ["gpt-6.1-sol", "system.ai.gpt-6.1-sol", "databricks-gpt-6.1-sol"]
)
def test_dotted_native_gpt_child_cache_writes_preserve_savings(events, model):
    write_price_cache(
        events.prices,
        {
            MAIN: ModelPrice(
                input=Decimal(10),
                output=Decimal(20),
                cache_read=Decimal(5),
                cache_write_5m=Decimal("12.5"),
            ),
            "system.ai.gpt-6-1-sol": ModelPrice(
                input=Decimal(2),
                output=Decimal(10),
                cache_read=Decimal("0.1"),
                cache_write_5m=Decimal("2.5"),
            ),
        },
    )
    events.spawn(model=model)
    events.child_turn(usage={**USAGE, "cacheWriteInputTokens": 100_000})
    assert events.display()["savings"] == {"saved": True, "amount": "$8.58", "percent": "76%"}


@pytest.mark.parametrize(
    "model,writes",
    [
        (MAIN, -1),
        (MAIN, True),
        (MAIN, 800_001),
        (None, 1),
        ("claude-opus-5-5", 1),
        ("custom.gpt-6-astra", 1),
        ("custom.gpt-6.1-sol", 1),
    ],
)
def test_invalid_or_unknown_native_cache_writes_are_not_priced(model, writes):
    assert (
        codex_savings.message_usage({**USAGE, "cacheWriteInputTokens": writes}, model=model) is None
    )


@pytest.mark.parametrize(
    "patch",
    [
        {"inputTokens": True},
        {"cachedInputTokens": 1_000_001},
        {"outputTokens": -1},
        {"reasoningOutputTokens": 100_001},
        {"inputTokens": 1.5},
    ],
)
def test_invalid_or_ambiguous_native_usage_is_not_priced(patch):
    assert codex_savings.message_usage({**USAGE, **patch}) is None


def test_shared_pricer_compares_routed_child_with_main_and_deduplicates(events):
    events.start(model=MAIN)
    events.response()
    events.response()
    events.spawn()
    events.child_turn()
    events.complete()
    events.response()  # a replay after completion is also the same billed response
    display = events.display()
    assert display["thread_id"] == "root"
    assert display["savings"] == {"saved": True, "amount": "$9.90", "percent": "45%"}


def test_unrouted_child_cost_is_identical_in_both_totals(events):
    events.spawn(routed=False)
    events.child_turn()
    assert events.display()["savings"] is None
    events.spawn("routed", call="second")
    events.child_turn("routed")
    assert events.display()["savings"] == {"saved": True, "amount": "$9.90", "percent": "82%"}


def test_nested_child_receipt_uses_its_native_agent_identity(events):
    events.spawn()
    events.spawn("grandchild", parent="child", call="nested")
    events.child_turn()
    events.child_turn("grandchild", "nested-turn")
    assert events.display()["savings"] == {"saved": True, "amount": "$19.80", "percent": "90%"}


def test_idle_main_model_switch_preserves_running_child_baseline(events):
    events.spawn()
    events.start("child", "background")
    events.emit("thread/settings/updated", {"threadId": "root", "threadSettings": {"model": CHEAP}})
    events.response("child", "background")
    events.complete("child", "background")
    assert events.display()["savings"] == {"saved": True, "amount": "$9.90", "percent": "90%"}


def test_expensive_route_reports_extra_cost(tmp_path):
    events = NativeEvents(tmp_path, model=CHEAP)
    try:
        events.spawn(model=MAIN)
        events.child_turn()
        assert events.display()["savings"] == {"saved": False, "amount": "$9.90", "percent": "900%"}
    finally:
        events.account.close()


def test_late_spawn_receipt_waits_instead_of_losing_fast_child(events):
    events.spawn(receipt=False)
    events.child_turn()
    assert events.display()["savings"] is None
    events.receipt()
    assert events.display()["savings"]["amount"] == "$9.90"


@pytest.mark.parametrize("kind", ["interacted", "interrupted", "completed"])
def test_later_v2_activity_preserves_child_attribution(events, kind):
    events.spawn()
    events.child_turn()
    events.emit(
        "item/completed",
        {
            "threadId": "root",
            "item": {
                "type": "subAgentActivity",
                "kind": kind,
                "id": "later-activity",
                "agentThreadId": "child",
                "model": None,
            },
        },
    )
    events.child_turn(turn="later-turn")
    assert events.display()["savings"] == {"saved": True, "amount": "$19.80", "percent": "90%"}


def test_disabled_usage_is_excluded_and_unrouted_identity_survives_warm_resume(events):
    events.spawn(routed=False)
    events.child_turn(enabled=False)
    events.spawn("routed", call="second")
    events.child_turn("routed", "before-off")
    before = events.display()["savings"]
    events.start("routed", "ends-off")
    events.response("routed", "ends-off", "ends-off", enabled=False)
    events.complete("routed", "ends-off")
    assert events.display()["savings"] == before
    events.open(resume=True)
    events.child_turn("child", "after-on")
    assert events.display()["savings"] == {"saved": True, "amount": "$9.90", "percent": "82%"}


def test_disabled_unknown_usage_does_not_invalidate_previous_savings(events):
    events.spawn()
    events.child_turn()
    before = events.display()["savings"]
    events.spawn("unattributed", receipt=False)
    events.start("unattributed", "off", enabled=False)
    events.emit(
        "rawResponse/completed",
        {"threadId": "unattributed", "turnId": "off", "usage": None},
        enabled=False,
    )
    events.complete("unattributed", "off")
    assert events.display()["savings"] == before


def test_warm_resume_uses_the_current_native_model(events):
    events.spawn()
    events.child_turn()
    assert events.display()["savings"]
    events.open(resume=True, model=CHEAP)
    events.start()
    events.response()
    events.complete()
    assert events.display()["savings"] == {"saved": True, "amount": "$9.90", "percent": "82%"}


@pytest.mark.parametrize("usage", [None, {}, {**USAGE, "cacheWriteInputTokens": 100}])
def test_missing_or_incomplete_usage_hides_the_whole_estimate(events, usage):
    events.spawn()
    events.child_turn()
    assert events.display()["savings"]
    events.child_turn(turn="missing", usage=usage)
    assert events.display()["savings"] is None


def test_response_id_with_conflicting_usage_hides_estimate(events):
    events.spawn()
    events.start("child", "child-turn")
    events.response("child", "child-turn")
    events.response("child", "child-turn", usage={**USAGE, "outputTokens": 200_000})
    events.complete("child", "child-turn")
    assert events.display()["savings"] is None


def test_pending_and_interrupted_work_cannot_reappear_as_savings(events):
    events.spawn()
    events.child_turn()
    assert events.display()["savings"]
    events.start(turn="interrupted")
    assert events.display()["savings"] is None
    events.response(turn="interrupted", response="interrupted")
    events.complete(turn="interrupted", status="interrupted")
    events.child_turn(turn="after-interruption")
    assert events.display()["savings"] is None
    events.reopen()
    assert events.display()["savings"] is None


def test_cold_resume_preserves_accounting_but_hides_an_unverifiable_estimate(events):
    events.spawn()
    events.child_turn()
    assert events.display()["savings"]
    path = next(events.account.directory.glob("*.json"))
    before = json.loads(path.read_text())["entries"]
    events.reopen()
    assert events.display()["savings"] is None
    assert json.loads(path.read_text())["entries"] == before
    events.start(turn="resumed", model=MAIN)
    # Cold resume cannot enable exact native response events on 0.171.0.
    events.emit(
        "thread/tokenUsage/updated",
        {"threadId": "root", "turnId": "resumed", "tokenUsage": {"total": USAGE}},
    )
    events.complete(turn="resumed")
    assert events.display()["savings"] is None


def test_new_native_session_and_workspace_do_not_inherit_an_estimate(events, tmp_path):
    events.spawn()
    events.child_turn()
    assert events.display()["savings"]
    events.open(root="new-session")
    assert events.display()["savings"] is None
    assert savings.usage_directory(tmp_path, WORKSPACE, agent="codex") != savings.usage_directory(
        tmp_path, WORKSPACE, agent="claude"
    )
    assert savings.usage_directory(
        tmp_path, WORKSPACE + "?w=1", agent="codex"
    ) != savings.usage_directory(tmp_path, WORKSPACE + "?w=2", agent="codex")


def test_another_writer_preserves_active_session_accounting(events):
    events.spawn()
    events.child_turn()
    before = events.display()["savings"]
    other = codex_savings.Accounting(events.controls, events.config)
    active = events.account
    events.account = other
    try:
        events.open()
        assert events.display()["savings"] is None
    finally:
        other.close()
        events.account = active
    assert events.display()["savings"] == before


def test_cold_resume_preserves_even_a_malformed_snapshot(events):
    corruption = "invalid json"
    events.spawn()
    events.child_turn()
    events.display()
    path = next(events.account.directory.glob("*.json"))
    path.write_text(corruption)
    events.reopen()
    assert events.display()["savings"] is None
    assert path.read_text() == corruption


def test_route_must_match_the_native_child_model(events):
    events.spawn(model=MAIN, receipt=False)
    events.receipt(model=CHEAP)
    events.child_turn()
    assert events.display()["savings"] is None


def test_missing_hook_decision_cannot_claim_a_native_spawn(events):
    events.spawn(receipt=False)
    events.emit(
        "item/completed",
        {
            "threadId": "root",
            "item": {
                "type": "collabAgentToolCall",
                "tool": "spawnAgent",
                "id": "missing-hook",
                "senderThreadId": "root",
                "receiverThreadIds": ["child"],
                "model": CHEAP,
            },
        },
    )
    events.child_turn()
    assert events.display()["savings"] is None


def test_missed_child_start_cannot_leave_partial_totals_visible(events):
    events.spawn()
    events.child_turn()
    assert events.display()["savings"]
    events.response(thread="unattributed-child")
    assert events.display()["savings"] is None


@pytest.mark.parametrize("routed", [True, False])
def test_spawn_without_child_events_hides_partial_totals(events, routed):
    events.spawn()
    events.child_turn()
    assert events.display()["savings"]
    # Legacy collaboration can deliver a spawn receipt without forwarding the
    # child's turn or response events. Its cost must not silently disappear.
    events.receipt("unobserved", call="second", routed=routed)
    assert events.display()["savings"] is None
    events.child_turn("unobserved", "observed-later")
    assert events.display()["savings"]


@pytest.mark.parametrize("method", ["model/rerouted", "item/started"])
def test_unknown_compaction_or_reroute_model_hides_estimate(events, method):
    events.spawn()
    events.child_turn()
    assert events.display()["savings"]
    message = codex_savings.Collector._event(
        "engine",
        {"method": method, "params": {"threadId": "root", "item": {"type": "contextCompaction"}}},
    )
    events.account.engine(message, True)
    assert events.display()["savings"] is None


def test_first_prompt_baseline_ends_on_manual_switch_and_old_work_stays_fixed(tmp_path):
    events = NativeEvents(tmp_path, first_prompt=True)
    try:
        events.account.tui({"method": "turn/start", "params": {"threadId": "root", "model": MAIN}})
        events.account.route("root", CHEAP)
        events.start()
        events.response()
        events.complete()
        assert events.display()["savings"] == {"saved": True, "amount": "$9.90", "percent": "90%"}
        events.emit(
            "thread/settings/updated", {"threadId": "root", "threadSettings": {"model": MAIN}}
        )
        events.emit(
            "thread/settings/updated", {"threadId": "root", "threadSettings": {"model": CHEAP}}
        )
        events.start(turn="manual", model=CHEAP)
        events.response(turn="manual", response="manual")
        events.complete(turn="manual")
        assert events.display()["savings"] == {"saved": True, "amount": "$9.90", "percent": "82%"}
    finally:
        events.account.close()


def test_unknown_and_expired_rates_hide_saved_totals(events):
    events.spawn()
    events.child_turn()
    assert events.display()["savings"]
    events.prices.unlink()
    assert events.display()["savings"] is None
    write_price_cache(
        events.prices,
        {
            MAIN: ModelPrice(input=Decimal(10), output=Decimal(20), cache_read=Decimal(5)),
            CHEAP: ModelPrice(input=Decimal(1), output=Decimal(2), cache_read=Decimal("0.5")),
        },
        now=1,
    )
    assert events.display()["savings"] is None


def test_delayed_controls_read_cannot_enable_past_usage(events):
    events.controls.write_text(json.dumps({ENABLE_SMART_ROUTING_SAVINGS_ENV_VAR: "0"}))
    received_at = events.controls.stat().st_mtime_ns
    events.controls.write_text("{}")
    os.utime(events.controls, ns=(received_at + 1_000_000, received_at + 1_000_000))
    assert codex_savings.enabled(events.controls, at_ns=received_at) is None
    events.spawn()
    events.child_turn(enabled=codex_savings.enabled(events.controls, at_ns=received_at))
    assert events.display()["savings"] is None
    events.child_turn(turn="later-known-turn")
    assert events.display()["savings"] is None
    events.open(root="fresh")
    events.spawn(child="fresh-child", parent="fresh")
    events.child_turn(child="fresh-child")
    assert events.display()["savings"] == {"saved": True, "amount": "$9.90", "percent": "90%"}


def test_collector_discards_prompt_and_delta_payloads():
    event = codex_savings.Collector._event(
        "tui",
        {
            "id": 1,
            "method": "turn/start",
            "params": {"threadId": "root", "model": MAIN, "input": [{"text": "private prompt"}]},
        },
    )
    assert "private prompt" not in json.dumps(event)
    assert (
        codex_savings.Collector._event(
            "engine", {"method": "item/agentMessage/delta", "params": {"delta": "private reply"}}
        )
        == {}
    )


def wait_until(predicate):
    deadline = time.monotonic() + 4
    while True:
        try:
            if predicate():
                return
        except PermissionError:
            # Windows can deny reads briefly while the collector replaces the footer.
            if time.monotonic() >= deadline:
                raise
        else:
            assert time.monotonic() < deadline, "Accounting did not finish"
        time.sleep(0.01)


def test_wait_until_does_not_hide_invalid_footer_json():
    with pytest.raises(json.JSONDecodeError):
        wait_until(lambda: json.loads("invalid footer"))
