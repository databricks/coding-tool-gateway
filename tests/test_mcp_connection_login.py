"""Browser connector sign-in with network, browser, and clock boundaries controlled."""

from __future__ import annotations

import io
import json
import subprocess
from urllib import error as urllib_error

import pytest

from ucode import databricks as db_mod
from ucode import mcp_connection_login as mcl
from ucode.os_compatibility import browser_cross_os

WS = "https://ws.staging.cloud.databricks.com"
AIGW_URL = f"{WS}/ai-gateway/mcp-services/system.ai.github"
SERVICE_URL = f"{WS}/api/2.1/unity-catalog/mcp-services/system.ai.github"
ACTIVE = {"provisioning_info": {"state": "ACTIVE"}}
FAILED = {"provisioning_info": {"state": "FAILED"}}


class TestConnectionFromUrl:
    def test_plain_endpoint(self):
        assert mcl.connection_from_url(AIGW_URL) == "system.ai.github"

    def test_with_trailing_path_and_query(self):
        assert mcl.connection_from_url(f"{AIGW_URL}/tools/list?x=1") == "system.ai.github"

    def test_non_aigw_url_is_none(self):
        assert mcl.connection_from_url(f"{WS}/api/2.0/mcp/functions/system/ai") is None

    def test_missing_service_is_none(self):
        assert mcl.connection_from_url(f"{WS}/ai-gateway/mcp-services/") is None


@pytest.fixture
def sign_in(monkeypatch):
    monkeypatch.delenv("DATABRICKS_BEARER", raising=False)
    monkeypatch.delenv("DATABRICKS_BEARER_COMMAND", raising=False)
    now = [100.0]
    monkeypatch.setattr(mcl.time, "monotonic", lambda: now[0])
    monkeypatch.setattr(mcl.time, "sleep", lambda seconds: now.__setitem__(0, now[0] + seconds))
    monkeypatch.setattr(mcl, "_LOGIN_TIMEOUT_SECONDS", 6)
    db_mod._remember_token(db_mod._token_memo_key(WS, "selected"), "selected-user-token", 3600)
    requests = []
    launches = []
    states = [404, ACTIVE]
    metadata = [{}]

    def urlopen(request, **kwargs):
        requests.append(request)
        if request.full_url.endswith("/user-credentials"):
            result = states.pop(0) if len(states) > 1 else states[0]
        else:
            result = metadata[0]
        if isinstance(result, Exception):
            raise result
        if isinstance(result, int):
            raise urllib_error.HTTPError(request.full_url, result, "test error", {}, None)
        body = result if isinstance(result, bytes) else json.dumps(result).encode()
        response = io.BytesIO(body)
        response.status = 200
        response.headers = {"X-Databricks-Org-Id": "12345"}
        return response

    def launch(argv, **kwargs):
        launches.append((argv, kwargs))
        return subprocess.CompletedProcess(argv, 0)

    monkeypatch.setattr(db_mod, "_http_open", urlopen)
    monkeypatch.setattr(browser_cross_os.subprocess_cross_os, "run", launch)
    return states, requests, launches, metadata
