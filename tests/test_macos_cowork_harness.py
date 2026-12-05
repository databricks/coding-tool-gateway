import importlib.util
import json
import os
import runpy
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts/cowork-inference/macos"
redact = runpy.run_path(str(SCRIPTS / "diagnostics.py"))["redact"]
controls = runpy.run_path(str(SCRIPTS / "controls.py"))
matches_labels = controls["matches_labels"]
claude_unavailable_details = controls["claude_unavailable_details"]


@pytest.mark.parametrize(
    ("error", "details"),
    [
        ("Claude window is unavailable", ("window", 0)),
        ("Claude window is unavailable (AX error -25204)", ("window", -25204)),
        ("Claude window is unavailable (AX error 0)", ("window", 0)),
        ("Claude window is unavailable (AX error 123456789012)", None),
        ("Claude process is unavailable", ("process", 0)),
        ("Claude process is unavailable (AX error -25204)", ("process", -25204)),
        ("Control unavailable: Show sidebar", None),
        ("Accessibility service is unavailable", None),
        ("Claude window is unavailable (AX error -25204) extra", None),
        ("AXPress failed for Show sidebar: -25204", None),
    ],
)
def test_claude_unavailable_details(error, details):
    assert claude_unavailable_details(error) == details


@pytest.mark.parametrize("existing", [None, ["Read(secret/**)"], ["WebSearch"]])
def test_mcp_search_policy_restores_profile_bytes(tmp_path, existing):
    profile = tmp_path / "profile.json"
    backup = tmp_path / "profile.backup"
    data = {
        "inferenceProvider": "gateway",
        "managedMcpServers": [
            {"name": "web_search", "args": ["mcp-proxy"], "env": {"EXISTING": "preserved"}},
            {"name": "other", "args": ["other-server"]},
        ],
    }
    if existing is not None:
        data["disabledBuiltinTools"] = existing
    original = (json.dumps(data, indent=4) + "\n").encode()
    profile.write_bytes(original)
    script = SCRIPTS.parent / "desktop-policy.py"
    args = [sys.executable, str(script), "apply", str(profile), str(backup)]
    result = subprocess.run(args, capture_output=True, text=True, check=False)
    assert result.returncode == 0, result.stderr
    actual = json.loads(profile.read_text())
    assert actual["managedMcpServers"] == [
        {
            "name": "web_search",
            "args": ["mcp-proxy"],
            "env": {"EXISTING": "preserved", "UCODE_RELAYED_PROXY_DIAGNOSTICS": "1"},
        },
        {"name": "other", "args": ["other-server"]},
    ]
    assert actual["disabledBuiltinTools"] == list(dict.fromkeys([*(existing or []), "WebSearch"]))
    assert backup.read_bytes() == original
    result = subprocess.run(
        [sys.executable, str(script), "restore", str(profile), str(backup)],
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stderr
    assert profile.read_bytes() == original
    assert not backup.exists()


def test_mcp_preflight_passes_connector_diagnostics_to_the_child():
    check = runpy.run_path(str(SCRIPTS.parent / "mcp-connect-check.py"))["check"]
    server = {
        "command": sys.executable,
        "args": [
            "-c",
            "import json,os; print(json.dumps({'id':1,'result':os.getenv('UCODE_RELAYED_PROXY_DIAGNOSTICS')}))",
        ],
        "env": {"UCODE_RELAYED_PROXY_DIAGNOSTICS": "1"},
    }
    result = check(server, {"PATH": os.environ.get("PATH", "")})
    assert result["initialized"]
    assert json.loads(result["stdout"])["result"] == "1"


@pytest.mark.parametrize("invalid", ["WebSearch", ["Read", 42]])
def test_mcp_search_policy_rejects_malformed_existing_rules(tmp_path, invalid):
    profile = tmp_path / "profile.json"
    backup = tmp_path / "profile.backup"
    original = json.dumps({"disabledBuiltinTools": invalid}).encode()
    profile.write_bytes(original)
    result = subprocess.run(
        [
            sys.executable,
            str(SCRIPTS.parent / "desktop-policy.py"),
            "apply",
            str(profile),
            str(backup),
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode != 0
    assert profile.read_bytes() == original
    assert not backup.exists()


def test_mcp_search_policy_refuses_to_overwrite_existing_backup(tmp_path):
    profile = tmp_path / "profile.json"
    backup = tmp_path / "profile.backup"
    original = b'{"inferenceProvider":"gateway"}'
    profile.write_bytes(original)
    backup.write_bytes(b"earlier backup")
    result = subprocess.run(
        [
            sys.executable,
            str(SCRIPTS.parent / "desktop-policy.py"),
            "apply",
            str(profile),
            str(backup),
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode != 0
    assert profile.read_bytes() == original
    assert backup.read_bytes() == b"earlier backup"


@pytest.mark.parametrize(
    ("snapshot", "expected"),
    [
        (["AXButton", "Start task", "", "", "", "1", "0"], True),
        (["AXButton", "Start task", "", "", "", "0", "0"], False),
        (["AXButton", "Start task later", "", "", "", "1", "0"], False),
        (["Start task"], False),
        ([], False),
    ],
)
def test_desktop_control_wait_requires_exact_enabled_label(snapshot, expected):
    assert matches_labels(json.dumps([snapshot]), "Start task", enabled=True) is expected


@pytest.mark.parametrize("answer", ["48213", "48214", "Reply with 48213", ""])
@pytest.mark.parametrize("finished", [True, False])
def test_desktop_response_requires_exact_answer_and_completion(answer, finished):
    rows = [["AXStaticText", "", f"Claude responded: {answer}", "", "", "1", "0"]]
    if finished:
        rows.append(["AXStaticText", "", "Claude finished the response", "", "", "1", "0"])
    assert matches_labels(
        json.dumps(rows),
        ("Claude responded: 48213", "Claude finished the response"),
        require_all=True,
    ) is (answer == "48213" and finished)


@pytest.mark.parametrize("value", ["\n", "\n\n", "line one\nline two | value"])
def test_desktop_prompt_with_multiline_value_remains_accessible(value):
    snapshot = json.dumps([["AXTextArea", "", "Write your prompt to Claude", value, "", "1", "0"]])
    assert matches_labels(snapshot, "Write your prompt to Claude", enabled=True)


@pytest.fixture
def harness(monkeypatch, tmp_path):
    monkeypatch.syspath_prepend(str(SCRIPTS))
    monkeypatch.setenv("RUNNER_TEMP", str(tmp_path))
    monkeypatch.setenv("GITHUB_ACTIONS", "true")
    monkeypatch.setenv("UCODE_TEST_WORKSPACE", "https://workspace.example")
    monkeypatch.setenv("DATABRICKS_BEARER", "test-bearer")
    modules = {}
    for name in ("terminal", "probe"):
        spec = importlib.util.spec_from_file_location(
            f"macos_cowork_{name}", SCRIPTS / f"{name}.py"
        )
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        modules[name] = module
    (tmp_path / "macos-cowork-evidence").mkdir()
    return SimpleNamespace(**modules, root=tmp_path)


@pytest.mark.parametrize(
    ("row", "expected"),
    [
        (["AXRadioButton", "", "Haiku Fastest", "", "", "1", "0"], "Haiku Fastest"),
        (["AXMenuItem", "Haiku", "", "", "", "1", "0"], "Haiku"),
        (["AXStaticText", "", "Haiku", "", "", "1", "0"], None),
        (["AXRadioButton", "", "Haiku Fastest", "", "", "0", "0"], None),
        (["AXRadioButton", "", "Haiku-dated Fastest", "", "", "1", "0"], None),
    ],
)
def test_model_option_requires_an_enabled_option_for_the_exact_label(row, expected):
    model_option_label = runpy.run_path(str(SCRIPTS / "controls.py"))["model_option_label"]
    assert model_option_label(json.dumps([row]), "Haiku") == expected


RELAY_HELPER_ARGS = ["claude-desktop-auth", "--relay", "--claude-binary", "/usr/local/bin/claude"]


@pytest.mark.parametrize(
    ("model", "wire_id"),
    [
        ("system.ai.gpt-5", "anthropic-aigw-115121115116101109.097105.103112116045053[1m]"),
        ("main.models.custom", "main.models.custom"),
        ("claude-haiku-4-5", "claude-haiku-4-5"),
    ],
)
def test_desktop_model_id_helper_entrypoint(model, wire_id):
    converted = subprocess.run(
        [
            sys.executable,
            str(SCRIPTS.parents[2] / "tests/integration/utils/model_discovery.py"),
            model,
        ],
        capture_output=True,
        text=True,
        timeout=10,
        check=True,
    )
    assert converted.stdout.strip() == wire_id


@pytest.fixture
def tasks(monkeypatch, tmp_path):
    monkeypatch.syspath_prepend(str(SCRIPTS))
    spec = importlib.util.spec_from_file_location("macos_cowork_tasks", SCRIPTS / "tasks.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    monkeypatch.setattr(module.Path, "home", lambda: tmp_path)
    return module


WEB_SEARCH_PROXY = {
    "name": "web_search",
    "transport": "stdio",
    "args": [
        "mcp-proxy",
        "--url",
        "https://workspace.example/ai-gateway/mcp-services/system.ai.web_search",
    ],
}


def test_connector_readiness_waits_for_new_connection(tmp_path):
    log = tmp_path / "main.log"
    log.write_text("[custom3p-mcp] connected { name: 'web_search' }\n")
    script = SCRIPTS.parent / "connector-readiness.py"
    proc = subprocess.Popen(
        [sys.executable, str(script), str(log), str(log.stat().st_size), "", "3"],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    try:
        import time

        time.sleep(0.1)
        assert proc.poll() is None
        with log.open("a") as stream:
            stream.write(
                "[custom3p-mcp] connected { name: 'web_search', toolCount: 1, auth: 'stdio' }\n"
            )
        stdout, stderr = proc.communicate(timeout=4)
        assert proc.returncode == 0, stderr
        assert "[custom3p-mcp] connected" in stdout
    finally:
        if proc.poll() is None:
            proc.kill()
            proc.communicate()


def test_connector_readiness_expired_deadline_reports_missing_connector(tmp_path):
    log = tmp_path / "main.log"
    log.write_text("still starting\n")
    result = subprocess.run(
        [sys.executable, str(SCRIPTS.parent / "connector-readiness.py"), str(log), "0", "", "0"],
        capture_output=True,
        text=True,
        check=False,
        timeout=3,
    )
    assert result.returncode != 0
    assert "web_search connector did not connect within the task deadline" in result.stderr


def test_connector_readiness_fails_fast_when_the_desktop_log_never_existed(tmp_path):
    log = tmp_path / "main.log"
    result = subprocess.run(
        [sys.executable, str(SCRIPTS.parent / "connector-readiness.py"), str(log), "0", "-", "5"],
        capture_output=True,
        text=True,
        check=False,
        timeout=3,
    )
    assert result.returncode != 0
    assert f"Desktop log not found at {log}" in result.stderr
    assert "cannot observe the web_search connector" in result.stderr


def test_connector_readiness_sentinel_prefix_hash_matches_the_real_hash(tmp_path):
    log = tmp_path / "main.log"
    log.write_text("startup\n")
    result = subprocess.run(
        [
            sys.executable,
            str(SCRIPTS.parent / "connector-readiness.py"),
            str(log),
            str(log.stat().st_size),
            "-",
            "1",
        ],
        capture_output=True,
        text=True,
        check=False,
        timeout=3,
    )
    assert result.returncode != 0
    assert "web_search connector did not connect within the task deadline" in result.stderr


def test_connector_readiness_reports_proxy_connection_failure(tmp_path):
    log = tmp_path / "main.log"
    log.write_text(
        "[custom3p-mcp] connect failed — parked for retry { name: 'web_search', error: 'Connection closed' }\n"
    )
    result = subprocess.run(
        [sys.executable, str(SCRIPTS.parent / "connector-readiness.py"), str(log), "0", "", "2"],
        capture_output=True,
        text=True,
        check=False,
        timeout=3,
    )
    assert result.returncode != 0
    assert "connect failed" in result.stderr and "Connection closed" in result.stderr


def test_connector_readiness_survives_a_parked_failure_until_the_lazy_retry(tmp_path):
    # A passing run parked the first connect and still reached the session with the
    # connector attached, so a parked failure must not end the wait early.
    log = tmp_path / "main.log"
    log.write_text(
        "[custom3p-mcp] connect failed — parked for retry { name: 'web_search', error: 'Connection closed' }\n"
    )
    script = SCRIPTS.parent / "connector-readiness.py"
    proc = subprocess.Popen(
        [sys.executable, str(script), str(log), str(log.stat().st_size), "", "5"],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    try:
        import time

        time.sleep(0.1)
        assert proc.poll() is None
        with log.open("a") as stream:
            stream.write(
                "[custom3p-mcp] lazy reconnect attempt { server: 'web_search' }\n"
                "[custom3p-mcp] connected { name: 'web_search', toolCount: 1, auth: 'stdio' }\n"
            )
        stdout, stderr = proc.communicate(timeout=6)
        assert proc.returncode == 0, stderr
        assert "[custom3p-mcp] connected" in stdout
    finally:
        if proc.poll() is None:
            proc.kill()
            proc.communicate()


def test_connector_readiness_accepts_replaced_log_longer_than_old_offset(tmp_path):
    import base64
    import hashlib

    log = tmp_path / "main.log"
    old = b"old log\n"
    digest = base64.b64encode(hashlib.sha256(old).digest()).decode()
    log.write_text("[custom3p-mcp] connected { name: 'web_search', toolCount: 1 }\n")
    result = subprocess.run(
        [
            sys.executable,
            str(SCRIPTS.parent / "connector-readiness.py"),
            str(log),
            str(len(old)),
            digest,
            "2",
        ],
        capture_output=True,
        text=True,
        check=False,
        timeout=3,
    )
    assert result.returncode == 0, result.stderr
    assert "[custom3p-mcp] connected" in result.stdout
