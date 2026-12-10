"""Native Smart Routing usage with the existing custom catalog services."""

import hashlib
import re

import pytest

from tests.integration.utils.evidence import (
    FileTask,
    agent_sessions,
    assert_completed_task_model,
    assert_subagent_routed,
    read_jsonl,
)
from tests.integration.utils.provider_catalog import (
    MODEL_SERVICE_PARENT_SCHEMA_HEADER,
    parse_codex_provider_catalog,
)
from tests.integration.utils.request_recorder import assert_served, served_inference_request

from .base import BaseCujTest
from .catalog_discovery_expectations import CODEX_DEFAULT, CODEX_MODELS, MODEL_SCHEMA
from .helpers.constants import CODEX
from .helpers.evidence import ROUTING_PATH, completed_codex_usage_reports, task_inference_request
from .helpers.terminal import Terminal

CUJ_NAME = "CUJ 3 · Custom-service Smart Routing usage"

pytestmark = [pytest.mark.managed, pytest.mark.catalog_discovery, pytest.mark.workspace_isolated]


class TestCatalogDiscoveryCodexSavings(BaseCujTest):
    WORKSPACE_URL = "https://dbc-bbdd5508-648e.cloud.databricks.com"

    @pytest.mark.codex
    @pytest.mark.tui
    @pytest.mark.harness_latest
    def test_catalog_discovery_codex_smart_router_usage(self, cuj):
        """Scenario: enable Smart Routing for custom UC services, delegate a file task, then ask for usage.

        Expected: the native parent and routed child complete the task on this schema's
        services, with paired gateway responses. The native usage tool and answer show
        priced actual/baseline totals and each service. Existing CUJ timeouts apply;
        no service, price, workspace setting, or model response is injected.
        """
        session, workspace, recorder = cuj
        previous = session.env.get("SMART_ROUTER_CONFIG_VERSION")
        session.env["SMART_ROUTER_CONFIG_VERSION"] = "subagent_orch_savings_v0_blind_subagent_model"
        try:
            recorder.configure_session(session, ["configure", "--skip-upgrade"])
            catalog = workspace.client.api_client.do(
                "GET",
                "/ai-gateway/codex/v1/models",
                headers={MODEL_SERVICE_PARENT_SCHEMA_HEADER: MODEL_SCHEMA},
            )
            assert set(parse_codex_provider_catalog(catalog)) == CODEX_MODELS
            task = FileTask(session)
            task.prompt = task.delegate_prompt
            decisions_path = session.home / ".ucode" / "codex-smart-routing-decisions.jsonl"
            decision_count = len(read_jsonl(decisions_path))
            checkpoint = recorder.checkpoint()
            recorder.prepare_launch()
            with Terminal(session, "catalog-discovery-codex-smart-router-usage", [CODEX]) as tui:
                tui.boot(timeout=150)
                tui.wait_until(
                    lambda: any(
                        request.path.endswith("/routes:validate")
                        for request in recorder.requests_after(checkpoint)
                    ),
                    "the startup model-list validation",
                )
                validations = []
                for request in recorder.requests_after(checkpoint):
                    if request.path.endswith("/routes:validate"):
                        response = recorder.response_for(request)
                        validations.append(
                            {
                                "request": request.payload,
                                "status": response.status_code,
                                "result": response.payload if response.status_code == 200 else None,
                            }
                        )
                session.record("catalog-discovery-routing-validation.json", validations)
                assert all(
                    item["status"] == 404
                    or (item["status"] == 200 and item["result"].get("is_supported") is True)
                    for item in validations
                ), f"The custom-service workspace must support Smart Routing: {validations}"
                tui.submit(task.prompt)
                tui.wait_until(
                    lambda: (
                        task.completed(session, CODEX, child=True)
                        and task.completed(session, CODEX)
                    ),
                    "the completed native child task and parent reply",
                )
                decisions = read_jsonl(decisions_path)[decision_count:]
                assert_subagent_routed(
                    session, CODEX, task, decision_ids={d["decision_id"] for d in decisions}
                )
                requests = recorder.requests_after(checkpoint)
                parent_request = task_inference_request(requests, CODEX, task.prompt)
                assert_served(recorder, parent_request, CODEX_DEFAULT)
                for decision in decisions:
                    assert decision["requested_model"] in CODEX_MODELS, decision
                    routes = [
                        request
                        for request in requests
                        if request.path == ROUTING_PATH
                        and hashlib.sha256(request.payload["task"]["prompt"].encode()).hexdigest()
                        == decision["task_sha256"]
                    ]
                    assert routes, decision
                    for request in routes:
                        response = recorder.response_for(request)
                        assert response.status_code == 200
                        selections = response.payload["route_selection"]
                        assert len(selections) == 1
                        assert selections[0]["route_option"]["model"] == decision["requested_model"]
                        inference = task_inference_request(
                            requests,
                            CODEX,
                            request.payload["task"]["prompt"],
                            after=request.sequence,
                        )
                        served = served_inference_request(recorder, requests, inference, CODEX)
                        assert_served(recorder, served, decision["requested_model"])
                assert_completed_task_model(session, CODEX, task.value, CODEX_DEFAULT)
                usage_records = {
                    path: len(records) for path, records in agent_sessions(session, CODEX).items()
                }
                tui.submit("$smart-router usage")
                tui.wait_until(
                    lambda: bool(completed_codex_usage_reports(session, usage_records)),
                    "the completed native usage command for custom model services",
                )
                reports = completed_codex_usage_reports(session, usage_records)
                for report in reports:
                    assert re.search(r"Actual estimated cost:\s+<?\$[\d,]+\.\d{4,6}", report)
                    assert re.search(r"Baseline estimated cost:\s+<?\$[\d,]+\.\d{4,6}", report)
                    assert "Usage by model\n" in report, report
                    models = report.split("Usage by model\n", 1)[1]
                    assert CODEX_DEFAULT in models, report
                    assert all(d["requested_model"] in models for d in decisions), report
                tui.wait_for(lambda screen: "Actual estimated cost:" in screen, "the usage report")
                session.record(
                    "catalog-discovery-codex-savings-ui.json",
                    {
                        "reports": reports,
                        "baseline_model": CODEX_DEFAULT,
                        "routed_models": sorted({d["requested_model"] for d in decisions}),
                        "terminal": {"rows": tui.screen.lines, "columns": tui.screen.columns},
                        "transcript": "".join(tui.output),
                        "screen": tui.visible,
                    },
                )
                tui.exit_normally()
        finally:
            if previous is None:
                session.env.pop("SMART_ROUTER_CONFIG_VERSION", None)
            else:
                session.env["SMART_ROUTER_CONFIG_VERSION"] = previous
