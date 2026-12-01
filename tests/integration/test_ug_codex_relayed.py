"""Codex access-token login and inference through the ChatGPT relay, with smart routing."""

import json

import pytest
from utils.constants import CODEX_RELAYED_MODEL
from utils.evidence import FileTask, assert_subagent_routed, fresh_id
from utils.request_recorder import TuiRequestRecorder
from utils.terminal import AgentTerminal

pytestmark = [pytest.mark.live, pytest.mark.codex, pytest.mark.codex_relay]


def test_ug_codex_relayed_completes_inference_through_the_relay(
    live_session, workspace, codex_relayed_provider, codex_access_token
):
    """Scenario: log in with an access token and ask Codex for a short reply through a relay MPS.

    Expected: native login succeeds, Codex completes a turn with the requested answer, and
    the loopback proxy forwards /v1/responses with HTTP 200. File tools, desktop configuration,
    and browser sign-in are outside this check.
    """
    session = live_session
    (session.home / ".codex").mkdir(exist_ok=True)
    session.env["CODEX_ACCESS_TOKEN"] = codex_access_token
    login = session.run(
        "-c",
        'cli_auth_credentials_store="file"',
        "login",
        "--with-access-token",
        binary=session.which("codex"),
        input_text=codex_access_token,
        timeout=60,
    )
    assert "Successfully logged in" in login.stdout + login.stderr
    session.record("model.json", {"model": CODEX_RELAYED_MODEL})
    answer = fresh_id()
    result = session.run(
        "codex",
        "--workspace",
        workspace,
        "--provider",
        codex_relayed_provider,
        "--",
        "exec",
        "--skip-git-repo-check",
        "--json",
        "-m",
        CODEX_RELAYED_MODEL,
        f"Reply with exactly {answer} and nothing else. Do not use tools.",
        timeout=180,
    )
    events = [json.loads(line) for line in result.stdout.splitlines()]
    assert any(event.get("type") == "turn.completed" for event in events), result.stdout
    answers = [
        event["item"]["text"].strip()
        for event in events
        if event.get("type") == "item.completed"
        and event.get("item", {}).get("type") == "agent_message"
    ]
    assert answers == [answer], result.stdout
    diagnostics = [
        json.loads(line.removeprefix("[ucode-relay] "))
        for line in result.stderr.splitlines()
        if line.startswith("[ucode-relay] ")
    ]
    requests = {
        event["request_id"]
        for event in diagnostics
        if event.get("event") == "request_start"
        and event.get("path") == "/v1/responses"
        and event.get("route") == "forward"
    }
    assert any(
        event.get("event") == "response_complete"
        and event.get("request_id") in requests
        and event.get("status") == 200
        for event in diagnostics
    ), result.stderr


@pytest.mark.codex_smart_routing
@pytest.mark.tui
def test_ug_codex_relayed_smart_routing_routes_a_delegated_task(
    live_session, workspace, codex_relayed_provider, codex_access_token
):
    """Scenario: sign in with a ChatGPT access token and launch smart-routed Codex on the
    relay provider, then delegate a hidden-file task to one native child.

    Expected: the routed session runs inside the relay proxy's lifetime, every routing
    request offers the relay provider's models with harness codex and selects one of them,
    the routed child and its parent return the hidden value, inference completes with real
    HTTP 200 responses through the loopback relay proxy, and the native TUI exits normally.
    """
    session = live_session
    (session.home / ".codex").mkdir(exist_ok=True)
    session.env["CODEX_ACCESS_TOKEN"] = codex_access_token
    login = session.run(
        "-c",
        'cli_auth_credentials_store="file"',
        "login",
        "--with-access-token",
        binary=session.which("codex"),
        input_text=codex_access_token,
        timeout=60,
    )
    assert "Successfully logged in" in login.stdout + login.stderr
    session.env["ENABLE_SMART_ROUTING_V2"] = "1"
    session.env["ENABLE_SMART_ROUTING_SUBAGENT_ONLY"] = "1"
    task = FileTask(session)
    prompt = (
        f'Delegate to one native child with task_name "ug_relayed_file". '
        "Set message to exactly the assignment between BEGIN and END, preserving the newline.\n"
        f"BEGIN\n{task.prompt}\nEND\n"
        "Do not read the file yourself. Wait for the child and return only its file value."
    )

    with TuiRequestRecorder(workspace) as recorder:
        checkpoint = recorder.checkpoint()
        with AgentTerminal(
            session,
            "codex",
            [
                str(session.binary),
                "codex",
                "--workspace",
                recorder.url,
                "--provider",
                codex_relayed_provider,
            ],
            "codex-relayed-smart-routing",
        ) as tui:
            tui.boot()
            tui.submit(prompt)
            tui.wait_for_task(task, timeout=300)
            tui.exit_normally()

        task.assert_completed(session, "codex")
        task.assert_completed(session, "codex", child=True)
        assert_subagent_routed(session, "codex", task)
        requests = recorder.requests_after(checkpoint)
        routes = [
            request
            for request in requests
            if request.method == "POST"
            and request.path.endswith("/routes:select")
            and task.filename in request.payload.get("task", {}).get("prompt", "")
        ]
        assert routes, "No real routing request for the relayed task"
        for route in routes:
            options = route.payload["route_options"]
            assert options, route.payload
            assert all(option["harness"] == "codex" for option in options), options
            response = recorder.response_for(route, timeout=240)
            assert response.status_code == 200, response.status_code
            selections = response.payload["route_selection"]
            assert selections, response.payload
            offered = {option["model"] for option in options}
            assert selections[0]["route_option"]["model"] in offered, selections
        inferences = [
            request
            for request in requests
            if request.method == "POST" and request.path.endswith("/v1/responses")
        ]
        assert inferences, "No real inference requests for the delegated task"
        for inference in inferences:
            response = recorder.response_for(inference, timeout=240)
            assert response.status_code == 200, response.status_code
        diagnostics = [
            json.loads(line.removeprefix("[ucode-relay] "))
            for line in tui.proxy_diagnostics.read_text().splitlines()
            if line.strip()
        ]
        relay_requests = {
            row["request_id"]
            for row in diagnostics
            if row.get("event") == "request_start"
            and row.get("path") == "/v1/responses"
            and row.get("route") == "forward"
        }
        assert relay_requests, diagnostics
        assert any(
            row.get("event") == "response_complete"
            and row.get("request_id") in relay_requests
            and row.get("status") == 200
            for row in diagnostics
        ), diagnostics
