"""Codex access-token login and a simple inference request through the ChatGPT relay."""

import json
import os
from contextlib import nullcontext

import pytest
from utils.constants import CODEX_RELAYED_MODEL
from utils.evidence import fresh_id
from utils.request_recorder import TuiRequestRecorder

pytestmark = [pytest.mark.live, pytest.mark.codex, pytest.mark.codex_relay]


def test_ug_codex_relayed_completes_inference_through_the_relay(
    live_session, workspace, codex_relayed_provider, codex_access_token
):
    """Scenario: log in with an access token and ask Codex for a short reply through a relay MPS.

    Expected: native login succeeds, its saved token works without CODEX_ACCESS_TOKEN,
    Codex completes a turn with the requested answer, and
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
    session.env.pop("CODEX_ACCESS_TOKEN")
    status = session.run("login", "status", binary=session.which("codex"), timeout=30)
    assert "access token" in status.stdout + status.stderr
    model_service = os.getenv("UG_INTEGRATION_CODEX_RELAY_MODEL_SERVICE")
    model = model_service or CODEX_RELAYED_MODEL
    session.record("model.json", {"model": model})
    if swap := os.getenv("UG_INTEGRATION_LITESWAP_ID"):
        session.env["UG_HEADERS"] = f"x-databricks-traffic-id: testenv://liteswap/{swap}"
    answer = fresh_id()
    with TuiRequestRecorder(workspace) if model_service else nullcontext() as recorder:
        result = session.run(
            "codex",
            "--workspace",
            recorder.url if recorder else workspace,
            *(
                ["--disable-smart-routing"]
                if model_service
                else ["--provider", codex_relayed_provider]
            ),
            "--",
            "exec",
            "--skip-git-repo-check",
            "--json",
            "-m",
            model,
            f"Reply with exactly {answer} and nothing else. Do not use tools.",
            timeout=180,
        )
        if recorder:
            workspace_requests = [
                request
                for request in recorder.requests_after(0)
                if request.method == "POST" and request.path == "/ai-gateway/codex/v1/responses"
            ]
            assert workspace_requests, "No Codex Responses request reached the workspace recorder"
            statuses = []
            for request in workspace_requests:
                assert request.payload["model"] == model
                assert request.headers.get("authorization") == "<redacted>"
                assert request.headers.get("x-databricks-ai-gateway-token") == "<redacted>"
                assert "databricks-model-provider-service" not in request.headers
                assert "x-ug-codex-session" not in request.headers
                response = recorder.response_for(request)
                statuses.append(response.status_code)
                if response.status_code == 200:
                    assert response.body
            session.record("workspace-relay-responses.json", {"model": model, "statuses": statuses})
            assert 200 in statuses, statuses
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
        and event.get("route") == ("relay-model-service" if model_service else "forward")
    }
    assert any(
        event.get("event") == "response_complete"
        and event.get("request_id") in requests
        and event.get("status") == 200
        for event in diagnostics
    ), result.stderr
