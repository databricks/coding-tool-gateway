"""Correlate native Desktop hook rewrites with live routing and completed child work."""

import hashlib
from collections import Counter

from .agents import codex
from .macos_app import matches


def assert_desktop_routing_features(output: str) -> dict[str, bool]:
    required = {"hooks", "multi_agent_v2"}
    flags = {
        fields[0]: fields[-1] == "true"
        for line in output.splitlines()
        if (fields := line.split()) and fields[0] in required
    }
    assert flags.keys() == required and all(flags.values()), (
        f"Embedded CLI did not enable required native features: {flags}"
    )
    return flags


def open_desktop_hook_review(app, tree: list[list[str]]) -> bool:
    for role in ("AXButton", "AXLink"):
        if any(matches(element, role, "Review hooks") for element in tree):
            app.session.record("desktop-hook-review-before.json", tree)
            app.click(role, "Review hooks")
            app.session.record("desktop-hook-review-open.json", app.read_tree())
            return True
    return False


def assert_desktop_routing_catalog(catalog: dict, bundled: dict, models: list[str]) -> list[dict]:
    selected = {entry["slug"]: entry for entry in catalog["models"]}
    native = {entry["slug"]: entry for entry in bundled["models"]}
    capabilities = []
    for model in models:
        (native_slug,) = codex.routing_native_slugs([model])
        assert model in selected and native_slug in selected, (
            f"Missing configured model/alias: {model}"
        )
        assert native_slug in native, (
            f"Desktop's embedded CLI bundle has no native metadata for {model}; "
            "use a compatible Desktop build. An independent CLI cannot supply its metadata."
        )
        for field in ("multi_agent_version", "multi_agent_tools_in_code_mode"):
            assert selected[model].get(field) == native[native_slug].get(field), (
                f"Configured {field} disagrees with Desktop's embedded metadata for {model}"
            )
            assert selected[native_slug].get(field) == native[native_slug].get(field), (
                f"Configured alias {field} disagrees with Desktop's embedded metadata for {model}"
            )
        capabilities.append(
            {
                "model": model,
                "native_slug": native_slug,
                "multi_agent_version": selected[model].get("multi_agent_version"),
                "multi_agent_tools_in_code_mode": selected[model].get(
                    "multi_agent_tools_in_code_mode"
                ),
            }
        )
        assert selected[model].get("multi_agent_tools_in_code_mode") is not False, (
            f"Configure preserved disabled code-mode delegation for {model}; "
            "use a compatible Desktop build. This probe will not alter the generated catalog."
        )
    return capabilities


def _assignment_key(text: str) -> tuple[str, int]:
    return hashlib.sha256(text.encode("utf-8")).hexdigest(), len(text)


def assert_desktop_routing_evidence(
    sessions: dict[str, list[dict]],
    hooks: list[dict],
    decisions: list[dict],
    receipts: list[dict],
    *,
    assignment: str,
    parent_model: str,
    filename: str,
    value: str,
) -> None:
    """Require the full chain; completed native turns are client-selected model evidence."""
    roots, children = [], []
    for path, records in sessions.items():
        metadata = next(
            (record["payload"] for record in records if record.get("type") == "session_meta"), {}
        )
        (children if codex.is_child_session(path, records) else roots).append((metadata, records))
    assert len(roots) == 1, "Expected one Desktop root"
    root, parent = roots[0]
    assert root.get("originator") == "Codex Desktop", root
    assert root.get("model_provider") == "Databricks", root
    parent_contexts = [row["payload"] for row in parent if row.get("type") == "turn_context"]
    assert parent_contexts and all(row.get("model") == parent_model for row in parent_contexts), (
        "Root model changed"
    )
    assert codex.completed_task_models(parent, value) == {parent_model}, "Root task incomplete"
    parent_turns = {row["turn_id"] for row in parent_contexts}

    assert hooks and decisions and receipts, "Missing native hook, real decision or HTTP receipt"
    route_outcomes = Counter()
    for receipt in receipts:
        request, response = receipt["request"], receipt["response"]
        assert receipt["status"] == 200, receipt
        selections = response.get("route_selection")
        assert isinstance(selections, list) and len(selections) == 1, response
        option = selections[0]["route_option"]
        assert option in request["route_options"], "Router chose an unoffered option"
        route_outcomes[(*_assignment_key(request["task"]["prompt"]), option["model"])] += 1
    assert route_outcomes == Counter(
        (decision.get("task_sha256"), decision.get("task_length"), decision.get("router_model"))
        for decision in decisions
    ), "Live routing responses and production decisions differ"

    matched_decisions, matched_children = set(), set()
    assignment_seen = False
    for hook in hooks:
        assert hook.get("returncode") == 0 and hook.get("explicit_opt_in") is True, hook
        payload = hook["input"]
        assert payload.get("session_id") == root["id"], "Hook belongs to another parent"
        original = payload["tool_input"]
        message = original.get("message")
        assert isinstance(message, str) and message.strip(), "Missing plaintext assignment"
        assignment_seen |= message == assignment
        digest, length = _assignment_key(message)
        linked = [
            decision
            for decision in decisions
            if decision.get("session_id") == payload["session_id"]
            and decision.get("tool_use_id") == payload.get("tool_use_id")
            and decision.get("task_sha256") == digest
            and decision.get("task_length") == length
        ]
        assert len(linked) == 1, "Hook has no unique correlated routing decision"
        decision = linked[0]
        matched_decisions.add(decision["decision_id"])
        assert decision["requested_model"] in codex.routing_native_slugs(
            [decision["router_model"]]
        ), "Requested native model differs from the live gateway selection"
        assert payload.get("tool_use_id"), "Native hook omitted call identity"
        output = hook["output"]["hookSpecificOutput"]
        assert output.get("hookEventName") == "PreToolUse", output
        assert output.get("permissionDecision") == "allow", output
        updated = output["updatedInput"]
        assert updated.get("model") == decision["requested_model"], "Rewrite differs from decision"
        assert updated["model"] != original.get("model"), "No model rewrite was exercised"
        assert updated["model"] not in codex.routing_native_slugs([parent_model]), (
            "Offer child models different from the fixed parent"
        )
        assert updated.get("message", message) == message, "Hook changed the assignment"
        target = f"/root/{updated['task_name']}"
        completed_children = []
        for metadata, records in children:
            spawn = metadata.get("source", {}).get("subagent", {}).get("thread_spawn", {})
            if spawn.get("parent_thread_id") != root["id"] or spawn.get("agent_path") != target:
                continue
            assert metadata.get("model_provider") == "Databricks", metadata
            received = any(
                row.get("type") == "response_item"
                and row.get("payload", {}).get("type") == "agent_message"
                and row["payload"].get("recipient") == target
                and any(
                    part.get("type") == "input_text" and part.get("text", "").endswith(message)
                    for part in row["payload"].get("content", [])
                )
                for row in records
            )
            assert received, "Child did not receive the routed assignment"
            child_turns = codex.completed_file_read_turns(records, filename, value) - parent_turns
            answered_turns = {
                row["payload"]["turn_id"]
                for row in records
                if row.get("type") == "event_msg"
                and row.get("payload", {}).get("type") == "task_complete"
                and value in (row["payload"].get("last_agent_message") or "")
            }
            contexts = {
                row["payload"]["turn_id"]: row["payload"]
                for row in records
                if row.get("type") == "turn_context"
                and row["payload"].get("turn_id") not in parent_turns
            }
            assert child_turns, "Routed child did not complete a real file read"
            assert child_turns <= answered_turns, (
                "Child file read did not produce the completed answer"
            )
            assert all(
                contexts[turn_id].get("model") == updated["model"] for turn_id in child_turns
            ), "Completed child used the wrong model"
            assert all(context.get("model") == updated["model"] for context in contexts.values()), (
                "Child changed models"
            )
            completed_children.append(metadata["id"])
        assert completed_children, "No native child executed the rewritten spawn"
        assert not matched_children.intersection(completed_children), (
            "A completed child cannot prove two separate spawn calls"
        )
        matched_children.update(completed_children)
    assert assignment_seen, "Requested complete assignment never reached the hook"
    assert matched_decisions == {decision["decision_id"] for decision in decisions}, (
        "Unmatched routing decision"
    )
    assert matched_children == {meta["id"] for meta, _ in children}, "Unmatched native child"
