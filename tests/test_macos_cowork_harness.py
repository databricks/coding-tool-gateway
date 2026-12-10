import hashlib
import importlib.util
import io
import json
import os
import re
import runpy
import select
import signal
import socket
import ssl
import stat
import subprocess
import sys
import time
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


@pytest.mark.skipif(os.name != "posix", reason="macOS setup uses POSIX shell")
@pytest.mark.parametrize("cache_hit", ["true", "false"])
def test_macos_install_uses_cached_dependencies_but_always_installs_checkout(tmp_path, cache_hit):
    # Stand-ins record dependency installer calls; the shell script is the subject.
    tools = tmp_path / "tools"
    runtime = tmp_path / "macos-desktop-runtime/bin"
    cli = tmp_path / "cowork-claude-2.1.290/node_modules/.bin"
    for directory in (tools, runtime, cli):
        directory.mkdir(parents=True)
    log = tmp_path / "commands"
    for path, body in (
        (tools / "uname", "echo Darwin"),
        (runtime / "uv", 'echo uv "$@" >> "$LOG"'),
        (runtime / "python", 'echo python "$@" >> "$LOG"'),
        (cli / "claude", 'echo claude "$@" >> "$LOG"'),
    ):
        path.write_text(f"#!/bin/sh\n{body}\n")
        path.chmod(0o755)
    env = {
        **os.environ,
        "PATH": f"{tools}:/usr/bin:/bin",
        "GITHUB_ACTIONS": "true",
        "RUNNER_TEMP": str(tmp_path),
        "GITHUB_PATH": str(tmp_path / "github-path"),
        "GITHUB_ENV": str(tmp_path / "github-env"),
        "LOG": str(log),
        "COWORK_RUNTIME_CACHE_HIT": cache_hit,
    }
    subprocess.run(["/bin/bash", str(SCRIPTS / "install-dependencies.sh")], env=env, check=True)
    calls = log.read_text()
    assert ("uv export" in calls) is (cache_hit != "true")
    assert ("--require-hashes" in calls) is (cache_hit != "true")
    assert "--no-deps ." in calls


@pytest.mark.skipif(os.name != "posix", reason="macOS native driver uses POSIX executables")
@pytest.mark.parametrize(
    ("entrypoint", "label", "error", "role", "enabled", "passes"),
    [
        ("ui", "Show sidebar", "Control disabled: Show sidebar", "AXButton", "1", True),
        ("onboarding", "Show sidebar", "Control disabled: Show sidebar", "AXButton", "1", True),
        ("new-task", "Show sidebar", "Control disabled: Show sidebar", "AXButton", "1", True),
        ("ui", "Show sidebar", "Control disabled: Show sidebar", "AXButton", "0", False),
        ("ui", "Show sidebar", "Control disabled: Show sidebar", "AXStaticText", "1", False),
        ("ui", "Show sidebar", "Control disabled: Show sidebar", "AXButton", "", False),
        ("ui", "Start task", "Control disabled: Start task", "AXButton", "1", False),
    ],
)
def test_sidebar_transition_through_native_process(
    tmp_path, entrypoint, label, error, role, enabled, passes
):
    ready = [
        [role, "", "Hide sidebar", "", "", enabled, "0"],
        ["AXButton", "New", "", "", "", "1", "0"],
        ["AXButton", "Scheduled", "", "", "", "1", "0"],
        ["AXWebArea", "New task - Claude", "", "", "", "1", "0"],
        ["AXTextArea", "", "Write your prompt to Claude", "", "", "1", "0"],
        ["AXButton", "", "Start task", "", "", "0", "0"],
    ]
    driver = tmp_path / "desktop-ui"
    initial_snapshots = {"ui": 0, "onboarding": 1, "new-task": 2}[entrypoint]
    # Only the external AX driver is controlled; the imported harness and waits stay real.
    driver.write_text(
        f"#!{sys.executable}\n"
        "import json, sys\n"
        "from pathlib import Path\n"
        "attempts = Path(__file__).with_name('attempts')\n"
        "if sys.argv[1] == 'snapshot':\n"
        "    state = Path(__file__).with_name('snapshots')\n"
        "    count = int(state.read_text()) if state.exists() else 0\n"
        "    state.write_text(str(count + 1))\n"
        f"    ready = {ready!r}\n"
        "    initial = [['AXButton', '', 'Show sidebar', '', '', '1', '0']]\n"
        f"    print(json.dumps(ready if count >= {initial_snapshots} else initial))\n"
        "else:\n"
        "    with attempts.open('a') as output: output.write(sys.argv[2] + '\\n')\n"
        "    if sys.argv[2] != 'New':\n"
        f"        print({error!r}, file=sys.stderr)\n"
        "        sys.exit(1)\n"
        "    print('clicked')\n"
    )
    driver.chmod(0o755)
    (tmp_path / "macos-cowork-evidence").mkdir()
    result = subprocess.run(
        [
            sys.executable,
            "-c",
            "import json, sys\n"
            f"sys.path.insert(0, {str(SCRIPTS)!r})\n"
            "import probe, tasks\n"
            f"entrypoint = {entrypoint!r}\n"
            "try:\n"
            "    if entrypoint == 'onboarding': result = probe.open_cowork()\n"
            "    elif entrypoint == 'new-task': result = tasks.new_task(probe)\n"
            f"    else: result = probe.ui('click', {label!r}, wait_until_enabled=False, timeout=1)\n"
            "    print(json.dumps({'passed': True, 'snapshot': result}))\n"
            "except RuntimeError as error:\n"
            "    print(json.dumps({'passed': False, 'error': str(error)}))\n",
        ],
        env={**os.environ, "RUNNER_TEMP": str(tmp_path), "HOME": str(tmp_path)},
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        timeout=15,
        check=True,
    )
    outcome = json.loads(result.stdout.splitlines()[-1])
    assert outcome["passed"] is passes, outcome
    if not passes:
        assert outcome["error"] == error
    elif entrypoint != "ui":
        assert json.loads(outcome["snapshot"]) == ready
    assert (tmp_path / "attempts").read_text().splitlines() == (
        ["Show sidebar", "New"] if entrypoint == "new-task" else [label]
    )


def test_desktop_evidence_redacts_credentials_and_preserves_diagnostics(monkeypatch):
    monkeypatch.setenv("DATABRICKS_BEARER", "ci-secret")
    monkeypatch.setenv("CLAUDE_CODE_OAUTH_TOKEN", "oauth-secret")
    text = (
        "failed ci-secret oauth-secret Authorization: Bearer unknown-secret "
        "eyJtest-header.test-payload.test-signature"
    )
    assert (
        redact(text) == "failed [REDACTED] [REDACTED] Authorization: Bearer [REDACTED] [REDACTED]"
    )
    assert redact("token sk-ant-oat01-unknown_secret-1") == "token [REDACTED]"
    fake_pat = "dapi" + "0" * 32 + "-2"  # built at runtime so it never looks like a token
    assert redact(f"pat {fake_pat} end") == "pat [REDACTED] end"
    assert redact("Claude responded: 48213") == "Claude responded: 48213"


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


@pytest.mark.skipif(os.name != "posix", reason="macOS probe uses POSIX signals")
@pytest.mark.parametrize(
    "failure",
    [
        None,
        "inference",
        "inference-log",
        "inference-log-cleanup",
        "inference-result-cleanup",
        "file",
        "file-stop",
        "file-setup",
        "file-log",
        "cleanup",
        "gated-success",
        "gated-startup-failure",
        "gated-missing-checkpoint",
        "gated-missing-shutdown",
        "gated-missing-log-parent",
    ],
)
def test_inference_and_file_share_owned_desktop_and_keep_independent_results(
    harness, tasks, monkeypatch, failure
):
    private = harness.root / "private"
    private.mkdir(mode=0o700)
    evidence = harness.probe.EVIDENCE
    if failure == "file-log":
        (evidence / "file/native.log").mkdir(parents=True)
    if failure in {"inference-log", "inference-log-cleanup"}:
        (evidence / "native.log").mkdir()
    if failure == "inference-result-cleanup":
        (evidence / "result.json").mkdir()
    events = []
    gated = True
    vm_log = harness.root / harness.probe.VM_LOG
    if gated:
        monkeypatch.setenv(harness.probe.ROUTING_BOOTSTRAP_ENV, "true")
        if failure != "gated-missing-log-parent":
            vm_log.parent.mkdir(parents=True)
            vm_log.write_text("2026-12-07 01:00:00 [info] [VM:start] Startup complete\n")
        if failure == "gated-missing-checkpoint":
            monkeypatch.setattr(harness.probe, "vm_log_checkpoint", lambda _log: None)
        if failure == "gated-missing-log-parent":
            monkeypatch.setattr(
                harness.probe,
                "vm_log_created_after_missing_checkpoint",
                lambda *_args: {"status": "proven", "reason": "verified", "proven": True},
            )

    class App:
        stopped = False

        def terminate(self):
            self.stopped = True
            if failure != "gated-missing-shutdown":
                with vm_log.open("a") as output:
                    output.write("2026-12-07 01:02:00 [info] [VM:shutdown] App quit, stopping VM\n")
            events.append("terminate")
            if failure in {"cleanup", "inference-log-cleanup", "inference-result-cleanup"}:
                raise OSError("termination failed")

        def wait(self, **kwargs):
            return 0

        def poll(self):
            return None if gated and not self.stopped else 0

    def launch(*args, **kwargs):
        if failure == "gated-missing-log-parent":
            assert vm_log.parent.is_dir()
            assert not vm_log.exists()
            events.append("prepared-log-parent")
        events.append("launch")
        kwargs["stdout"].write("inference-only\n")
        marker = "Startup failed" if failure == "gated-startup-failure" else "Startup complete"
        with vm_log.open("a") as output:
            output.write(f"2026-12-07 01:01:00 [info] [VM:start] {marker}\n")
        return App()

    def configure():
        (evidence / "configuration.json").write_text(json.dumps({"label": "model"}))
        return "model"

    def print_phase(message, **kwargs):
        if message == "Cowork inference passed":
            offset = int((private / "native-offset.txt").read_text())
            assert offset == (private / "native.log").stat().st_size
        print(message, **kwargs)

    def wait_for(*args, **kwargs):
        if failure == "inference" and args[0] == (
            "Claude responded: 48213",
            "Claude finished the response",
        ):
            raise RuntimeError("inference failed")
        return "[]"

    def run_task(desktop, task, report, deadline):
        assert events == (
            ["prepared-log-parent", "launch"]
            if failure == "gated-missing-log-parent"
            else ["launch"]
        )
        if gated:
            baseline = json.loads((evidence / "result.json").read_text())
            assert baseline["vmStartupPhases"]["startup-before-stop"]["passed"] is True
        assert Path(task["expectedFile"]).read_text() == task["expected"]
        with (private / "native.log").open("a") as log:
            log.write("file-only\n")
        if failure == "file-stop":
            raise harness.probe.ProbeStopped("probe stopped by SIGALRM")
        if failure == "file":
            raise RuntimeError("file failed")
        report["responseAsserted"] = True

    prepare_task = tasks.prepare_task

    def prepare(capability, desktop):
        if failure == "file-setup":
            raise RuntimeError("file setup failed")
        return prepare_task(capability, desktop)

    # Desktop and Accessibility are external; exercise the real phase lifecycle and file preparation.
    monkeypatch.setattr(
        harness.probe, "process", SimpleNamespace(popen=launch, run=lambda *a, **k: None)
    )
    monkeypatch.setattr(
        harness.probe,
        "sys",
        SimpleNamespace(
            platform="darwin", modules=sys.modules, exception=sys.exception, stderr=sys.stderr
        ),
    )
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: harness.root))
    monkeypatch.setitem(sys.modules, "tasks", tasks)
    monkeypatch.setitem(sys.modules, harness.probe.__name__, harness.probe)
    monkeypatch.setattr(harness.probe, "configure", configure)
    monkeypatch.setattr(harness.probe, "print", print_phase, raising=False)
    monkeypatch.setattr(harness.probe, "wait_for", wait_for)
    monkeypatch.setattr(harness.probe, "ui", lambda *a, **k: "[]")
    monkeypatch.setattr(harness.probe, "open_cowork", lambda: "[]")
    monkeypatch.setattr(harness.probe, "select_model", lambda *a: "model")
    monkeypatch.setattr(tasks, "new_task", lambda desktop: "[]")
    monkeypatch.setattr(tasks, "run_startup_probe", lambda *_args: None)
    monkeypatch.setattr(tasks, "prepare_task", prepare)
    monkeypatch.setattr(tasks, "run_task", run_task)
    monkeypatch.setattr(tasks, "capture_sessions", lambda *a: None)

    if failure == "inference-result-cleanup":
        with pytest.raises(IsADirectoryError):
            harness.probe.run_inference_task(private, "file")
        assert events == ["launch", "terminate"]
        return
    assert harness.probe.run_inference_task(private, "file") == (
        1
        if failure
        in {
            "inference",
            "inference-log",
            "inference-log-cleanup",
            "file-log",
            "file",
            "file-stop",
            "file-setup",
            "cleanup",
            "gated-startup-failure",
            "gated-missing-checkpoint",
            "gated-missing-shutdown",
        }
        else 0
    )
    assert events == (
        ["prepared-log-parent", "launch", "terminate"]
        if failure == "gated-missing-log-parent"
        else ["launch", "terminate"]
    )
    first = json.loads((evidence / "result.json").read_text())
    baseline_failed = failure in {
        "inference",
        "inference-log",
        "inference-log-cleanup",
        "gated-startup-failure",
        "gated-missing-checkpoint",
    }
    assert first["responseAsserted"] is not baseline_failed
    if failure in {"gated-startup-failure", "gated-missing-checkpoint"}:
        assert first["taskPassed"] is True
        assert first["failurePhase"] == "vm_startup"
    if failure == "inference-log-cleanup":
        assert first["logError"] and first["cleanupError"] == "termination failed"
    if not baseline_failed:
        second = json.loads((evidence / "file/result.json").read_text())
        assert second["responseAsserted"] is (
            failure in {None, "gated-success", "gated-missing-log-parent"}
        )
        assert first["vmStartupPhases"]["startup-before-stop"]["passed"] is True
        if failure in {None, "gated-success", "gated-missing-log-parent"}:
            assert second["vmStartupPhases"]["startup-before-stop"]["startupState"] == "ready"
            names = [item["event"] for item in second["vmStartupAfterCleanup"]["events"]]
            assert names == ["startup_complete", "shutdown_started"]
            assert (
                second["vmStartupPhases"]["startup-before-stop-recheck"]["startupState"] == "ready"
            )
        else:
            assert (
                second.get("error")
                or second.get("cleanupError")
                or second.get("logError")
                or second.get("vmStartupCleanupError")
            )
        if failure not in {"file-setup", "file-log"}:
            assert (evidence / "native.log").read_text() == "inference-only\n"
            assert (evidence / "file/native.log").read_text() == "file-only\n"
        if failure == "cleanup":
            assert second["cleanupError"] == "termination failed"
        if failure == "file-log":
            assert second["logError"]
    else:
        assert not (evidence / "file/result.json").exists()
    if failure is None:
        active_log = private / (private / "native-log-path.txt").read_text()
        assert not active_log.exists()
        capture = json.loads((private / "native-log-capture.json").read_text())
        assert capture["logName"] == "native.log"
        assert capture["offset"] == len("inference-only\n")
        assert capture["sourceSize"] == len("inference-only\nfile-only\n")
        assert harness.terminal.cleanup(private, "", "file") == []
        assert not private.exists()
        assert (evidence / "file/native.log").read_text() == "file-only\n"


@pytest.mark.skipif(os.name != "posix", reason="macOS probe uses POSIX signals")
@pytest.mark.parametrize(
    "failure",
    [None, "inference", "mcp", "restore", "replacement", "needs-kill", "desktop-still-live"],
)
def test_inference_and_mcp_apply_policy_before_launch_and_restore_after_exit(
    harness, tasks, monkeypatch, failure
):
    private = harness.root / "private"
    private.mkdir(mode=0o700)
    evidence = harness.probe.EVIDENCE
    profile = harness.root / harness.probe.DESKTOP_PROFILE
    profile.parent.mkdir(parents=True)
    original = json.dumps(
        {
            "managedMcpServers": [
                {
                    "name": tasks.FIXTURE["mcpServer"],
                    "transport": "stdio",
                    "args": [
                        "mcp-proxy",
                        "--url",
                        "https://workspace.example/ai-gateway/mcp-services/"
                        + tasks.FIXTURE["mcpService"],
                    ],
                }
            ]
        }
    ).encode()
    events = []
    clock = [0.0]
    inspections = [0]

    class App:
        def terminate(self):
            events.append("terminate")
            assert "WebSearch" in json.loads(profile.read_text())["disabledBuiltinTools"]

        def wait(self, **kwargs):
            return 0

        def poll(self):
            return 0

    def configure():
        profile.write_bytes(original)
        (evidence / "configuration.json").write_text(json.dumps({"label": "model"}))
        return "model"

    def native_run(args, **kwargs):
        if args[0] == "/usr/bin/pkill":
            events.append("stop-bundle")
            return subprocess.CompletedProcess(args, 0)
        if args[0] == "/usr/bin/pgrep":
            inspections[0] += 1
            live = (
                failure == "desktop-still-live"
                or (failure == "needs-kill" and events.count("stop-bundle") == 1)
                or (failure == "replacement" and inspections[0] == 1)
            )
            return subprocess.CompletedProcess(args, 0 if live else 1)
        if len(args) > 1 and str(args[1]).endswith("desktop-policy.py"):
            events.append(args[2])
            if args[2] == "restore" and failure == "restore":
                raise subprocess.CalledProcessError(1, args)
            return subprocess.run(args, **kwargs)
        return subprocess.CompletedProcess(args, 0, stdout="{}", stderr="")

    def launch(*args, **kwargs):
        assert events == ["apply", "checkpoint"]
        assert "WebSearch" in json.loads(profile.read_text())["disabledBuiltinTools"]
        events.append("launch")
        return App()

    def checkpoint(path):
        events.append("checkpoint")
        return 42, "before launch"

    def wait_connector(path, offset, prefix, deadline):
        assert (offset, prefix) == (42, "before launch")
        assert events == ["apply", "checkpoint", "launch"]

    def wait_for(*args, **kwargs):
        if failure == "inference" and args[0] == (
            "Claude responded: 48213",
            "Claude finished the response",
        ):
            raise RuntimeError("inference failed")
        return "[]"

    def run_task(desktop, task, report, deadline):
        assert task["mcpServer"] == tasks.FIXTURE["mcpServer"]
        if failure == "mcp":
            raise RuntimeError("MCP failed")
        report["responseAsserted"] = True

    # Native app/Accessibility and live connector are external; policy and phase lifecycle remain real.
    monkeypatch.setattr(harness.probe, "process", SimpleNamespace(run=native_run, popen=launch))
    monkeypatch.setattr(tasks, "process", SimpleNamespace(run=native_run))
    monkeypatch.setattr(
        harness.probe,
        "time",
        SimpleNamespace(
            monotonic=lambda: clock[0],
            sleep=lambda seconds: clock.__setitem__(0, clock[0] + seconds),
        ),
    )
    monkeypatch.setattr(
        harness.probe,
        "sys",
        SimpleNamespace(
            platform="darwin",
            modules=sys.modules,
            executable=sys.executable,
            exception=sys.exception,
            stderr=sys.stderr,
        ),
    )
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: harness.root))
    monkeypatch.setitem(sys.modules, "tasks", tasks)
    monkeypatch.setitem(sys.modules, harness.probe.__name__, harness.probe)
    monkeypatch.setattr(harness.probe, "configure", configure)
    monkeypatch.setattr(harness.probe, "wait_for", wait_for)
    monkeypatch.setattr(harness.probe, "ui", lambda *a, **k: "[]")
    monkeypatch.setattr(harness.probe, "open_cowork", lambda: "[]")
    monkeypatch.setattr(harness.probe, "select_model", lambda *a: "model")
    monkeypatch.setattr(tasks, "log_checkpoint", checkpoint)
    monkeypatch.setattr(tasks, "wait_for_connector", wait_connector)
    monkeypatch.setattr(tasks, "new_task", lambda desktop: "[]")
    monkeypatch.setattr(tasks, "run_task", run_task)
    monkeypatch.setattr(tasks, "capture_sessions", lambda *a: None)
    assert harness.probe.run_inference_task(private, "mcp") == (
        1 if failure in {"inference", "restore", "desktop-still-live"} else 0
    )
    stops = ["stop-bundle"] * (2 if failure in {"needs-kill", "desktop-still-live"} else 1)
    assert events == ["apply", "checkpoint", "launch", "terminate"] + stops + (
        [] if failure == "desktop-still-live" else ["restore"]
    )
    if failure == "replacement":
        assert inspections[0] == 2
    if failure not in {"restore", "desktop-still-live"}:
        assert profile.read_bytes() == original
        assert not (harness.root / "cowork-desktop-policy.backup").exists()
    else:
        assert (harness.root / "cowork-desktop-policy.backup").exists()
    if failure == "inference":
        assert not (evidence / "mcp/result.json").exists()
    else:
        result = json.loads((evidence / "mcp/result.json").read_text())
        assert result["responseAsserted"] is (failure in {None, "replacement", "needs-kill"})
        if failure in {"restore", "desktop-still-live"}:
            assert "policyRestoreError" in result


@pytest.mark.parametrize(
    ("operation", "error", "ax_status", "recorded_operation"),
    [
        ("pid", "Claude window is unavailable (AX error -25204)", -25204, "pid"),
        ("snapshot", "Claude window is unavailable", 0, "snapshot"),
        ("private-operation", "Claude window is unavailable", 0, "other"),
    ],
)
def test_accessibility_window_failure_retains_bounded_metadata(
    harness, monkeypatch, operation, error, ax_status, recorded_operation
):
    # Native Accessibility is unavailable; keep the real failure-to-artifact path.
    monkeypatch.setattr(
        harness.probe,
        "process",
        SimpleNamespace(
            run=lambda args, **kwargs: subprocess.CompletedProcess(args, 1, stderr=error)
        ),
    )
    with pytest.raises(RuntimeError, match="Claude window is unavailable"):
        harness.probe.ui(operation, "private-label", "private-prompt", wait_until_enabled=False)
    path = harness.probe.EVIDENCE / "accessibility-failures.jsonl"
    text = path.read_text()
    event = json.loads(text)
    assert event["operation"] == recorded_operation
    assert event["ax_status"] == ax_status
    assert event["at"]
    assert "private" not in text


def test_accessibility_capture_failure_preserves_original_error(harness, monkeypatch):
    monkeypatch.setattr(harness.probe, "EVIDENCE", harness.root / "missing")
    monkeypatch.setattr(
        harness.probe,
        "process",
        SimpleNamespace(
            run=lambda args, **kwargs: subprocess.CompletedProcess(
                args, 1, stderr="Claude window is unavailable (AX error -25204)"
            )
        ),
    )
    with pytest.raises(RuntimeError) as failure:
        harness.probe.ui("pid")
    assert str(failure.value) == "Claude window is unavailable (AX error -25204)"


def test_accessibility_capture_stays_bounded(harness, monkeypatch):
    path = harness.probe.EVIDENCE / "accessibility-failures.jsonl"
    path.write_text("x" * 16_384)
    monkeypatch.setattr(
        harness.probe,
        "process",
        SimpleNamespace(
            run=lambda args, **kwargs: subprocess.CompletedProcess(
                args, 1, stderr="Claude window is unavailable"
            )
        ),
    )
    with pytest.raises(RuntimeError, match="Claude window is unavailable"):
        harness.probe.ui("snapshot")
    assert path.stat().st_size == 16_384


def test_accessibility_capture_does_not_swallow_probe_stop(harness, monkeypatch):
    monkeypatch.setattr(
        harness.probe,
        "process",
        SimpleNamespace(
            run=lambda args, **kwargs: subprocess.CompletedProcess(
                args, 1, stderr="Claude window is unavailable"
            )
        ),
    )
    original_open = Path.open

    def open_with_stop(path, *args, **kwargs):
        if path.name == "accessibility-failures.jsonl":
            raise harness.probe.ProbeStopped("probe stopped")
        return original_open(path, *args, **kwargs)

    monkeypatch.setattr(Path, "open", open_with_stop)
    with pytest.raises(harness.probe.ProbeStopped, match="probe stopped"):
        harness.probe.ui("snapshot")


def test_configure_reads_profile_from_current_home(harness, monkeypatch):
    monkeypatch.setattr(harness.probe.Path, "home", lambda: harness.root)
    monkeypatch.setattr(harness.probe, "MCP_SERVICE", "")
    monkeypatch.setattr(harness.probe, "RELAY", False)
    monkeypatch.setattr(harness.probe, "PROVIDER", "")
    profile = (
        harness.root / "Library/Application Support/Claude-3p/configLibrary/"
        "5b36a0b9-b56d-47cf-b6a4-0904e0bc14f6.json"
    )
    profile.parent.mkdir(parents=True)
    profile.write_text(
        json.dumps(
            {"inferenceProvider": "gateway", "inferenceModels": [{"name": harness.probe.MODEL}]}
        )
    )
    monkeypatch.setattr(
        harness.probe,
        "process",
        SimpleNamespace(
            run=lambda args, **kwargs: subprocess.CompletedProcess(args, 0, stdout="", stderr="")
        ),
    )
    assert harness.probe.configure() == harness.probe.MODEL
    assert (harness.root / ".databrickscfg").is_file()


@pytest.mark.parametrize(
    ("layout", "missing_control"),
    [
        ("cowork-tab", None),
        ("claude-tab", None),
        ("sidebar-cowork", None),
        ("sidebar-claude", None),
        ("sidebar-auto-opens", None),
        ("sidebar-invalid-element", None),
        ("claude-tab", "Scheduled"),
        ("claude-tab", "Write your prompt to Claude"),
        ("claude-tab", "Start task"),
        ("claude-tab", "New task - Claude"),
    ],
)
def test_cowork_navigation_requires_complete_task_screen(
    harness, monkeypatch, layout, missing_control
):
    task_rows = [
        ["AXButton", "", "Hide sidebar", "", "", "1", "0"],
        ["AXWebArea", "New task - Claude", "", "", "", "1", "0"],
        ["AXRadioButton", "", "Claude", "1", "", "1", "0"],
        ["AXButton", "Scheduled", "", "", "", "1", "0"],
        ["AXTextArea", "", "Write your prompt to Claude", "\n", "", "1", "0"],
        ["AXButton", "", "Start task", "", "", "0", "0"],
    ]
    task_snapshot = json.dumps([row for row in task_rows if missing_control not in row])
    cowork_tab = json.dumps([["AXButton", "", "Cowork", "", "", "1", "0"]])
    snapshot = task_snapshot if layout == "claude-tab" else cowork_tab
    if layout.startswith("sidebar-"):
        snapshot = json.dumps([["AXButton", "", "Show sidebar", "", "", "1", "0"]])
    now = 0

    def advance(seconds):
        nonlocal now
        now += seconds

    def native_ui(args, **kwargs):
        nonlocal snapshot
        operation, *labels = args[1:]
        if operation == "snapshot":
            return subprocess.CompletedProcess(args, 0, stdout=snapshot)
        if operation == "click" and labels == ["Show sidebar"]:
            snapshot = cowork_tab if layout == "sidebar-cowork" else task_snapshot
            if layout == "sidebar-auto-opens":
                return subprocess.CompletedProcess(
                    args, 1, stderr="Control unavailable: Show sidebar"
                )
            if layout == "sidebar-invalid-element":
                return subprocess.CompletedProcess(
                    args, 1, stderr="AXPress failed for Show sidebar: -25202"
                )
        elif operation == "click" and labels == ["Cowork"]:
            snapshot = task_snapshot
        else:
            pytest.fail(f"Unexpected native UI action: {args[1:]}")
        return subprocess.CompletedProcess(args, 0, stdout="clicked")

    # Native Accessibility is unavailable here; navigation and readiness checks stay real.
    monkeypatch.setattr(harness.probe, "process", SimpleNamespace(run=native_ui))
    monkeypatch.setattr(
        harness.probe, "time", SimpleNamespace(monotonic=lambda: now, sleep=advance)
    )
    if missing_control:
        with pytest.raises(RuntimeError, match="Timed out waiting for"):
            harness.probe.open_cowork()
        assert now == 60
        assert (harness.root / "macos-cowork-evidence/last-ui.json").read_text() == task_snapshot
    else:
        assert harness.probe.open_cowork() == task_snapshot
        assert now == 0
        navigation = (harness.root / "macos-cowork-evidence/navigation-ui.json").read_text()
        assert matches_labels(navigation, ("Cowork", "Scheduled"), enabled=True)


@pytest.mark.parametrize(
    ("label", "status", "role", "enabled", "expected_error"),
    [
        ("Show sidebar", -25202, "AXButton", "1", None),
        ("Show sidebar", -25202, "AXButton", "0", "AXPress failed for Show sidebar: -25202"),
        ("Show sidebar", -25202, "AXStaticText", "1", "AXPress failed for Show sidebar: -25202"),
        ("Show sidebar", -25204, "AXButton", "1", "AXPress failed for Show sidebar: -25204"),
        ("Start task", -25202, "AXButton", "1", "AXPress failed for Start task: -25202"),
    ],
)
def test_stale_sidebar_press_requires_enabled_postcondition_without_replay(
    harness, monkeypatch, label, status, role, enabled, expected_error
):
    now = 0
    presses = []

    def advance(seconds):
        nonlocal now
        now += seconds

    def native_ui(args, **kwargs):
        if args[1] == "snapshot":
            return subprocess.CompletedProcess(
                args, 0, stdout=json.dumps([[role, "", "Hide sidebar", "", "", enabled, "0"]])
            )
        presses.append(args[1:])
        return subprocess.CompletedProcess(args, 1, stderr=f"AXPress failed for {label}: {status}")

    # Only the native AX boundary is controlled; the shared UI and bounded wait stay real.
    monkeypatch.setattr(harness.probe, "process", SimpleNamespace(run=native_ui))
    monkeypatch.setattr(
        harness.probe, "time", SimpleNamespace(monotonic=lambda: now, sleep=advance)
    )
    if expected_error:
        with pytest.raises(RuntimeError, match=expected_error):
            harness.probe.ui("click", label, wait_until_enabled=False, timeout=3)
    else:
        harness.probe.ui("click", label, wait_until_enabled=False, timeout=3)
    assert presses == [["click", label]]
    assert now == (3 if label == "Show sidebar" and status == -25202 and expected_error else 0)


@pytest.mark.parametrize("stopped", [False, True])
def test_stale_sidebar_verification_spawn_failure_preserves_error(harness, monkeypatch, stopped):
    error = "AXPress failed for Show sidebar: -25202"
    failure = harness.probe.ProbeStopped("probe stopped") if stopped else OSError("cannot spawn")
    presses = []

    def native_ui(args, **kwargs):
        if args[1] == "snapshot":
            raise failure
        presses.append(args[1:])
        return subprocess.CompletedProcess(args, 1, stderr=error)

    monkeypatch.setattr(harness.probe, "process", SimpleNamespace(run=native_ui))
    with pytest.raises(type(failure) if stopped else RuntimeError) as raised:
        harness.probe.ui("click", "Show sidebar", wait_until_enabled=False)
    if stopped:
        assert raised.value is failure
    else:
        assert str(raised.value) == error
        assert raised.value.__cause__ is failure
    assert presses == [["click", "Show sidebar"]]


def test_new_task_recovers_a_stale_sidebar_press_without_replaying_it(harness, tasks, monkeypatch):
    snapshot = json.dumps([["AXButton", "", "Show sidebar", "", "", "1", "0"]])
    task_snapshot = json.dumps(
        [
            ["AXButton", "", "Hide sidebar", "", "", "1", "0"],
            ["AXButton", "New", "", "", "", "1", "0"],
            ["AXButton", "Scheduled", "", "", "", "1", "0"],
            ["AXWebArea", "New task - Claude", "", "", "", "1", "0"],
            ["AXTextArea", "", "Write your prompt to Claude", "", "", "1", "0"],
            ["AXButton", "", "Start task", "", "", "0", "0"],
        ]
    )
    presses = []

    def native_ui(args, **kwargs):
        nonlocal snapshot
        if args[1] == "snapshot":
            return subprocess.CompletedProcess(args, 0, stdout=snapshot)
        presses.append(args[2])
        if args[2] == "Show sidebar":
            snapshot = task_snapshot
            return subprocess.CompletedProcess(
                args, 1, stderr="AXPress failed for Show sidebar: -25202"
            )
        assert args[2] == "New"
        return subprocess.CompletedProcess(args, 0, stdout="clicked")

    monkeypatch.setattr(harness.probe, "process", SimpleNamespace(run=native_ui))
    assert tasks.new_task(harness.probe) == task_snapshot
    assert presses == ["Show sidebar", "New"]


@pytest.mark.parametrize("recovers", [True, False])
def test_accessibility_timeout_uses_remaining_wait_budget(harness, monkeypatch, recovers):
    now = 0
    calls = []
    snapshot = json.dumps([["AXButton", "Ready", "", "", "", "1", "0"]])

    def advance(seconds):
        nonlocal now
        now += seconds

    def snapshot_process(args, **kwargs):
        calls.append(kwargs["timeout"])
        if recovers and len(calls) == 2:
            return subprocess.CompletedProcess(args, 0, stdout=snapshot)
        advance(kwargs["timeout"])
        raise subprocess.TimeoutExpired(args, kwargs["timeout"])

    # Accessibility calls require macOS; the polling and deadline logic stay real.
    monkeypatch.setattr(harness.probe, "process", SimpleNamespace(run=snapshot_process))
    monkeypatch.setattr(
        harness.probe, "time", SimpleNamespace(monotonic=lambda: now, sleep=advance)
    )
    if recovers:
        assert harness.probe.wait_for("Ready", timeout=60) == snapshot
        assert calls == [45, 13]
    else:
        with pytest.raises(RuntimeError, match="Timed out waiting for Ready"):
            harness.probe.wait_for("Ready", timeout=60)
        assert now == 60
        assert calls == [45, 13]
        assert "timed out" in (harness.root / "macos-cowork-evidence/last-ui.json").read_text()
        state = json.loads((harness.probe.EVIDENCE / "wait-state.json").read_text())
        assert state["condition"]["labels"] == "Ready"
        assert state["elapsedSeconds"] == 60
        assert "timed out" in state["lastObservation"]


@pytest.mark.parametrize(
    ("restart", "relaunched_at"),
    [
        ("during", 100),
        # The marker landed after an earlier wait, e.g. during a click.
        ("between", 100),
        ("handled", 60),
        # The log rotated below the handled count before this restart.
        ("rotated", 100),
        (None, 60),
        # Repeated failures get one grace period, not an unbounded wait.
        ("looping", 180),
    ],
)
def test_wait_outlasts_desktop_relaunch_after_vm_startup_failure(
    harness, monkeypatch, restart, relaunched_at
):
    now = 0
    ready = json.dumps([["AXButton", "Show sidebar", "", "", "", "1", "0"]])
    marker = f"2026-12-05 00:42:50 [info] {harness.probe.VM_RESTART_MARKER}\n"
    vm_log = harness.root / harness.probe.VM_LOG
    vm_log.parent.mkdir(parents=True)
    vm_log.write_text(marker if restart in ("between", "handled") else "[VM:start] memory=4GB\n")
    handled = {"handled": 1, "rotated": 3}.get(restart, 0)
    monkeypatch.setattr(harness.probe, "handled_vm_restarts", handled)

    def advance(seconds):
        nonlocal now
        now += seconds

    def snapshot(*args, **kwargs):
        if restart == "rotated" and now == 10:
            vm_log.write_text("rotated\n")
        if (restart in ("during", "rotated") and now == 20) or restart == "looping":
            with vm_log.open("a") as log:
                log.write(marker)
        # Desktop drains its VM for a minute, then relaunches on its home page.
        if restart == "looping" or now < 100:
            raise RuntimeError("Claude process is unavailable")
        return ready

    monkeypatch.setattr(harness.probe.Path, "home", lambda: harness.root)
    monkeypatch.setattr(harness.probe, "ui", snapshot)
    monkeypatch.setattr(
        harness.probe, "time", SimpleNamespace(monotonic=lambda: now, sleep=advance)
    )
    if restart in ("during", "between", "rotated"):
        assert harness.probe.wait_for("Show sidebar", timeout=60) == ready
    else:
        with pytest.raises(RuntimeError, match="Timed out waiting for Show sidebar"):
            harness.probe.wait_for("Show sidebar", timeout=60)
    assert now == relaunched_at


def test_short_successful_wait_does_not_overwrite_wait_evidence(harness, monkeypatch):
    now = 0
    snapshots = iter(["[]", json.dumps([["AXButton", "Ready", "", "", "", "1", "0"]])])
    previous = harness.probe.EVIDENCE / "wait-state.json"
    previous.write_text("previous failure")

    def advance(seconds):
        nonlocal now
        now += seconds

    monkeypatch.setattr(harness.probe, "ui", lambda *args, **kwargs: next(snapshots))
    monkeypatch.setattr(
        harness.probe, "time", SimpleNamespace(monotonic=lambda: now, sleep=advance)
    )
    harness.probe.wait_for("Ready", timeout=60)
    assert previous.read_text() == "previous failure"


def _row(label, enabled="1"):
    return ["AXButton", "", label, "", "", enabled, "0"]


@pytest.mark.parametrize("initial", ["Model: Haiku", "Model: Haiku Extended"])
def test_model_selection_keeps_the_target_when_already_selected(harness, monkeypatch, initial):
    def unexpected_action(args, **kwargs):
        pytest.fail(f"Unexpected native UI action: {args[1:]}")

    # Native Accessibility is unavailable here; the selection decision stays real.
    monkeypatch.setattr(harness.probe, "process", SimpleNamespace(run=unexpected_action))
    snapshot = json.dumps([_row("Write your prompt to Claude"), _row(initial)])
    assert harness.probe.select_model(snapshot, "Haiku") == initial


@pytest.mark.parametrize("picker_works", [True, False])
def test_model_selection_switches_from_desktop_default(harness, monkeypatch, picker_works):
    now = 0
    snapshot = json.dumps([_row("Model: Claude Sonnet 3.7")])
    actions = []

    def advance(seconds):
        nonlocal now
        now += seconds

    def native_ui(args, **kwargs):
        nonlocal snapshot
        operation, *labels = args[1:]
        if operation == "snapshot":
            return subprocess.CompletedProcess(args, 0, stdout=snapshot)
        actions.append(labels[0])
        if labels == ["Model: Claude Sonnet 3.7"]:
            snapshot = json.dumps(
                [
                    _row("Model: Claude Sonnet 3.7"),
                    ["AXStaticText", "", "Haiku", "", "", "1", "0"],
                    ["AXRadioButton", "", "Haiku Fastest for quick answers", "", "", "1", "0"],
                ]
            )
        elif labels == ["Haiku Fastest for quick answers"]:
            snapshot = json.dumps([_row("Model: Haiku" if picker_works else "Model: Other")])
        return subprocess.CompletedProcess(args, 0, stdout="clicked")

    # Native Accessibility is unavailable here; picker navigation and waits stay real.
    monkeypatch.setattr(harness.probe, "process", SimpleNamespace(run=native_ui))
    monkeypatch.setattr(
        harness.probe, "time", SimpleNamespace(monotonic=lambda: now, sleep=advance)
    )
    if picker_works:
        assert harness.probe.select_model(snapshot, "Haiku") == "Model: Claude Sonnet 3.7"
    else:
        with pytest.raises(RuntimeError, match="Timed out waiting for"):
            harness.probe.select_model(snapshot, "Haiku")
    assert actions == ["Model: Claude Sonnet 3.7", "Haiku Fastest for quick answers"]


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


def test_model_selection_requires_an_enabled_model_picker(harness):
    snapshot = json.dumps([_row("Model: Haiku", enabled="0")])
    with pytest.raises(RuntimeError, match="did not show a model picker"):
        harness.probe.select_model(snapshot, "Haiku")


RELAY_HELPER_ARGS = ["claude-desktop-auth", "--relay", "--claude-binary", "/usr/local/bin/claude"]


@pytest.mark.parametrize(
    ("provider", "relay", "headers", "helper_args", "error"),
    [
        ("", False, {}, ["claude-desktop-auth"], None),
        ("", False, {"Databricks-Model-Service-Parent-Schema": "system.ai"}, [], None),
        ("", False, {"Databricks-Model-Provider-Service": "main.mps"}, [], "expected ''"),
        ("", False, {"Databricks-Model-Service-Parent-Schema": "main.x"}, [], "system.ai"),
        ("main.mps", False, {"Databricks-Model-Provider-Service": "main.mps"}, [], None),
        ("main.mps", False, {}, [], "expected 'main.mps'"),
        ("main.mps", False, {"Databricks-Model-Provider-Service": "main.other"}, [], "main.other"),
        (
            "main.mps",
            False,
            {"Databricks-Model-Provider-Service": "main.mps"},
            RELAY_HELPER_ARGS,
            "relay mode",
        ),
        (
            "main.relay",
            True,
            {"Databricks-Model-Provider-Service": "main.relay"},
            RELAY_HELPER_ARGS,
            None,
        ),
        (
            "main.relay",
            True,
            {"Databricks-Model-Provider-Service": "main.relay"},
            ["claude-desktop-auth"],
            "relay mode",
        ),
        (
            "main.relay",
            True,
            {"Databricks-Model-Provider-Service": "main.relay"},
            ["claude-desktop-auth", "--relay"],
            "Claude CLI binary",
        ),
        (
            "main.mps",
            False,
            {"Databricks-Model-Provider-Service": "main.mps"},
            ["claude-desktop-auth", "--claude-binary", "/usr/local/bin/claude"],
            "Claude CLI binary",
        ),
    ],
)
def test_profile_must_use_the_selected_model_source(
    harness, monkeypatch, provider, relay, headers, helper_args, error
):
    monkeypatch.setattr(harness.probe, "PROVIDER", provider)
    monkeypatch.setattr(harness.probe, "RELAY", relay)
    profile = {
        "inferenceProvider": "gateway",
        "inferenceCustomHeaders": headers,
        "inferenceCredentialHelperArgs": helper_args,
    }
    if error:
        with pytest.raises(RuntimeError, match=error):
            harness.probe.check_model_source(profile)
    else:
        harness.probe.check_model_source(profile)


@pytest.mark.parametrize(
    ("provider", "token"), [("", "token"), ("main.relay", ""), ("main.relay", " ")]
)
def test_relay_probe_requires_service_and_subscription_token(harness, monkeypatch, provider, token):
    monkeypatch.setattr(harness.probe, "PROVIDER", provider)
    monkeypatch.setattr(harness.probe, "RELAY", True)
    monkeypatch.setenv("CLAUDE_CODE_OAUTH_TOKEN", token)
    with pytest.raises(RuntimeError, match="CLAUDE_CODE_OAUTH_TOKEN"):
        harness.probe.configure()


@pytest.mark.parametrize(("returncode", "stdout"), [(1, "unexpected-output"), (0, "")])
def test_pat_setup_failure_retains_redacted_traceback(harness, monkeypatch, returncode, stdout):
    monkeypatch.setattr(harness.probe, "MCP_SERVICE", "system.ai.web_search")
    monkeypatch.setattr(harness.probe, "RELAY", False)
    stderr = (
        "desktop-pat.py call /api/2.0/token/create test-bearer\n"
        + "traceback context\n" * 50
        + "URLError: nodename nor servname provided, or not known"
    )
    # PAT creation needs the live workspace; exercise only the failed subprocess result.
    monkeypatch.setattr(
        harness.probe.process,
        "run",
        lambda *args, **kwargs: SimpleNamespace(
            returncode=returncode, stdout=stdout, stderr=stderr
        ),
    )
    with pytest.raises(RuntimeError, match="Could not mint the Desktop PAT"):
        harness.probe.configure()
    saved = (harness.probe.EVIDENCE / "desktop-pat-stderr.txt").read_text()
    assert saved == stderr.replace("test-bearer", "[REDACTED]")
    assert "desktop-pat.py call /api/2.0/token/create" in saved[:-500]
    assert "unexpected-output" not in saved


def test_probe_reads_its_model_source_from_the_environment(harness, monkeypatch):
    monkeypatch.setenv("UG_COWORK_PROVIDER", "main.relay")
    monkeypatch.setenv("UG_COWORK_MODEL", "claude-haiku-4-5-20251001")
    monkeypatch.setenv("UG_COWORK_RELAY", "true")
    spec = importlib.util.spec_from_file_location("macos_cowork_probe_env", SCRIPTS / "probe.py")
    probe = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(probe)
    assert (probe.PROVIDER, probe.MODEL, probe.RELAY) == (
        "main.relay",
        "claude-haiku-4-5-20251001",
        True,
    )
    assert harness.probe.MODEL == "system.ai.claude-haiku-4-5"


@pytest.mark.parametrize("label", [None, "Haiku"])
def test_target_model_label_is_unambiguous(harness, label):
    target = {"name": harness.probe.MODEL, "labelOverride": label}
    other = {"name": "system.ai.other-model", "labelOverride": "Other"}
    assert harness.probe.configured_model_label({"inferenceModels": [target, other]}) == (
        label or harness.probe.MODEL
    )


@pytest.mark.parametrize(
    ("model", "wire_id"),
    [
        ("system.ai.gpt-5", "anthropic-aigw-115121115116101109.097105.103112116045053[1m]"),
        ("main.models.custom", "main.models.custom"),
        ("claude-haiku-4-5", "claude-haiku-4-5"),
    ],
)
@pytest.mark.parametrize("provider", ["", "main.models.provider"])
def test_canonical_model_selects_its_desktop_wire_id(
    harness, monkeypatch, model, wire_id, provider
):
    monkeypatch.setattr(harness.probe, "MODEL", model)
    monkeypatch.setattr(harness.probe, "PROVIDER", provider)
    target_id = model if provider else wire_id
    profile = {"inferenceModels": [{"name": target_id, "labelOverride": "Requested model"}]}

    assert harness.probe.configured_model_label(profile) == "Requested model"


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


@pytest.mark.parametrize("other", [{"name": "Haiku"}, {"name": "other", "labelOverride": "Haiku"}])
def test_target_model_rejects_duplicate_display_labels(harness, other):
    models = [{"name": harness.probe.MODEL, "labelOverride": "Haiku"}, other]
    with pytest.raises(RuntimeError, match="label is ambiguous"):
        harness.probe.configured_model_label({"inferenceModels": models})


@pytest.mark.parametrize("target_count", [0, 2])
def test_target_model_must_appear_exactly_once(harness, target_count):
    models = [{"name": harness.probe.MODEL}] * target_count
    with pytest.raises(RuntimeError, match="model missing or ambiguous"):
        harness.probe.configured_model_label({"inferenceModels": models})


@pytest.mark.skipif(os.name != "posix", reason="macOS probe uses POSIX signals and permissions")
@pytest.mark.parametrize("failure", ["launch", "cleanup", "native_log", "result"])
def test_probe_failures_preserve_evidence_and_restore_signals(harness, monkeypatch, failure):
    private = harness.root / "private"
    private.mkdir(mode=0o700)
    evidence = harness.root / "macos-cowork-evidence"
    profile = harness.root / (
        "Library/Application Support/Claude-3p/configLibrary/"
        "5b36a0b9-b56d-47cf-b6a4-0904e0bc14f6.json"
    )
    profile.parent.mkdir(parents=True)
    profile.write_text(
        json.dumps(
            {
                "inferenceProvider": "gateway",
                "inferenceModels": [{"name": harness.probe.MODEL}],
            }
        )
    )
    if failure == "native_log":
        (evidence / "native.log").mkdir()
    if failure == "result":
        (evidence / "result.json").mkdir()

    def run_native(args, **kwargs):
        if Path(args[0]).name == "desktop-ui":
            raise OSError("Accessibility unavailable")
        return subprocess.CompletedProcess(args, 0, stdout="configured", stderr="")

    def terminate():
        raise PermissionError("Cannot terminate Claude test-bearer")

    def launch_native(args, **kwargs):
        assert stat.S_IMODE(os.fstat(kwargs["stdout"].fileno()).st_mode) == 0o600
        kwargs["stdout"].write("native test-bearer")
        if failure != "cleanup":
            raise OSError("Claude launch failed test-bearer")
        return SimpleNamespace(terminate=terminate)

    # Native UG/Claude/Accessibility boundaries are unavailable in this component test.
    monkeypatch.setattr(
        harness.probe, "process", SimpleNamespace(run=run_native, popen=launch_native)
    )
    monkeypatch.setattr(
        harness.probe, "sys", SimpleNamespace(platform="darwin", executable=sys.executable)
    )
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: harness.root))
    handlers = {sig: signal.getsignal(sig) for sig in (signal.SIGTERM, signal.SIGALRM)}
    if failure == "result":
        with pytest.raises(OSError):
            harness.probe.main(private)
    else:
        assert harness.probe.main(private) == 1
        report = json.loads((evidence / "result.json").read_text())
        assert report["responseAsserted"] is False
        if failure == "cleanup":
            assert report["error"] == "Accessibility unavailable"
            assert report["cleanupError"] == "Cannot terminate Claude [REDACTED]"
        else:
            assert report["error"] == "Claude launch failed [REDACTED]"
        if failure == "native_log":
            assert report["logError"]
    assert {sig: signal.getsignal(sig) for sig in handlers} == handlers
    assert signal.alarm(0) == 0
    if failure == "native_log":
        assert (private / "native.log").read_text() == "native test-bearer"
    else:
        assert (evidence / "native.log").read_text() == "native [REDACTED]"
        assert not (private / "native.log").exists()


@pytest.mark.parametrize("relay", [True, False])
@pytest.mark.parametrize("expected_model", [None, "system.ai.gpt-6-luna"])
def test_terminal_forwards_only_the_probe_environment(harness, monkeypatch, relay, expected_model):
    monkeypatch.setenv("UNRELATED_SECRET", "unrelated")
    source = {
        "UG_COWORK_PROVIDER": "main.relay" if relay else "main.mps",
        "UG_COWORK_MODEL": "claude-haiku-4-5-20251001",
        "UG_COWORK_RELAY": "true" if relay else "false",
        "UG_COWORK_ROUTING_BOOTSTRAP": "true",
        "GITHUB_RUN_ID": "12345",
        "GITHUB_RUN_ATTEMPT": "2",
        "GITHUB_JOB": "cowork-inference-macos",
        "GITHUB_SHA": "a" * 40,
        "GITHUB_SERVER_URL": "https://github.com",
        "GITHUB_REPOSITORY": "databricks/unity-gateway",
    }
    if expected_model is not None:
        source["UG_COWORK_VERIFY_MODEL"] = expected_model
    else:
        monkeypatch.delenv("UG_COWORK_VERIFY_MODEL", raising=False)
    if relay:
        source["CLAUDE_CODE_OAUTH_TOKEN"] = "oauth-secret"
    else:
        monkeypatch.delenv("CLAUDE_CODE_OAUTH_TOKEN", raising=False)
    for key, value in source.items():
        monkeypatch.setenv(key, value)
    forwarded = {}

    def capture_environment(args, **kwargs):
        forwarded.update(json.loads((Path(args[-1]).parent / "environment.json").read_text()))
        raise OSError("Terminal launch failed")

    # Terminal.app is a native launch boundary unavailable on non-macOS runners.
    monkeypatch.setattr(harness.terminal, "process", SimpleNamespace(run=capture_environment))
    with pytest.raises(OSError, match="Terminal launch failed"):
        harness.terminal.run_terminal()
    expected = {
        "UCODE_TEST_WORKSPACE": "https://workspace.example",
        "DATABRICKS_BEARER": "test-bearer",
        "RUNNER_TEMP": str(harness.root),
        "GITHUB_ACTIONS": "true",
        "PATH": os.environ["PATH"],
        **source,
    }
    assert forwarded == expected


def test_terminal_launch_failure_removes_credentials_and_retains_diagnostics(harness, monkeypatch):
    def fail_to_open_terminal(args, **kwargs):
        private = Path(args[-1]).parent
        if os.name == "posix":
            assert stat.S_IMODE(private.stat().st_mode) == 0o700
            assert stat.S_IMODE((private / "environment.json").stat().st_mode) == 0o600
        (private / "output.txt").write_text("launch failed test-bearer")
        raise OSError("Terminal launch failed")

    # Terminal.app is a native launch boundary unavailable on non-macOS runners.
    monkeypatch.setattr(harness.terminal, "process", SimpleNamespace(run=fail_to_open_terminal))
    with pytest.raises(OSError, match="Terminal launch failed"):
        harness.terminal.run_terminal()
    assert not list(harness.root.glob("macos-probe-*"))
    text = (harness.root / "macos-cowork-evidence/terminal.txt").read_text()
    assert "launch failed [REDACTED]" in text
    assert "Terminal launch failed" in text
    assert "test-bearer" not in text
    assert json.loads(
        (harness.root / "macos-cowork-evidence/terminal-outcome-inference.json").read_text()
    ) == {
        "schemaVersion": 1,
        "capability": "inference",
        "passed": False,
        "complete": True,
    }


@pytest.mark.skipif(os.name != "posix", reason="macOS cleanup uses POSIX process groups")
@pytest.mark.parametrize("invalid_group", [True, False])
@pytest.mark.parametrize("launch_error", [True, False])
def test_cleanup_errors_still_remove_credentials_and_keep_logs(
    harness, monkeypatch, invalid_group, launch_error
):
    def open_terminal(args, **kwargs):
        if args[0] == "/bin/ps":
            return subprocess.CompletedProcess(args, 0, stdout="12345 S\n")
        private = Path(args[-1]).parent
        (private / "pid.txt").write_text("1" if invalid_group else "12345")
        (private / "status.txt").write_text("0")
        (private / "output.txt").write_text("terminal output test-bearer\n")
        (private / "native.log").write_text("Authorization: Bearer test-bearer")
        if launch_error:
            raise OSError("Original probe failure")
        return subprocess.CompletedProcess(args, 0)

    def deny_kill(*args):
        assert not invalid_group, "An invalid process group must never be signalled"
        raise PermissionError("Cannot signal process group")

    # Terminal launch and OS permission errors are controlled; cleanup stays real.
    monkeypatch.setattr(harness.terminal, "process", SimpleNamespace(run=open_terminal))
    monkeypatch.setattr(harness.terminal.os, "killpg", deny_kill)
    error_type = OSError if launch_error else RuntimeError
    error_message = "Original probe failure" if launch_error else "Terminal probe cleanup failed"
    with pytest.raises(error_type, match=error_message):
        harness.terminal.run_terminal()
    assert not list(harness.root.glob("macos-probe-*"))
    evidence = harness.root / "macos-cowork-evidence"
    text = (evidence / "terminal.txt").read_text()
    assert "terminal output [REDACTED]" in text
    assert ("Refusing" if invalid_group else "Cannot signal") in text
    if launch_error:
        assert "Original probe failure" in text
    assert (evidence / "native.log").read_text() == "Authorization: Bearer [REDACTED]"


def test_terminal_surfaces_wait_and_failure_diagnostics(harness, monkeypatch, capsys):
    def open_terminal(args, **kwargs):
        private = Path(args[-1]).parent
        (private / "output.txt").write_text(
            'Cowork wait: {"condition":"native task", "elapsedSeconds":300}\n'
            "Cowork probe error: parent turn did not complete\n"
            "unrelated native chatter\n"
        )
        (private / "status.txt").write_text("1")
        return subprocess.CompletedProcess(args, 0)

    monkeypatch.setattr(harness.terminal, "process", SimpleNamespace(run=open_terminal))
    assert harness.terminal.run_terminal() == 1
    console = capsys.readouterr().out
    assert "elapsedSeconds" in console and "parent turn did not complete" in console
    assert "unrelated native chatter" not in console


def test_terminal_forwards_only_valid_startup_recovery_markers(harness, monkeypatch, capsys):
    marker = {
        "schemaVersion": 1,
        "journeyId": "inference-file",
        "firstStartupOutcome": "failure",
        "firstFailureReason": "native_vm_connection_timeout",
        "finalStartupOutcome": "success",
        "startupAttemptCount": 2,
        "recovered": True,
        "complete": True,
    }
    valid = "UG_COWORK_STARTUP_RECOVERY " + json.dumps(marker, separators=(",", ":"))

    def open_terminal(args, **kwargs):
        private = Path(args[-1]).parent
        (private / "output.txt").write_text(
            valid
            + '\nUG_COWORK_STARTUP_RECOVERY {"secret":"must-not-forward"}\n'
            + 'UG_COWORK_STARTUP_RECOVERY {"overallJourneyVerdict":"success"}\n'
            + "UG_COWORK_STARTUP_RECOVERY malformed\n"
        )
        (private / "status.txt").write_text("0")
        return subprocess.CompletedProcess(args, 0)

    monkeypatch.setattr(harness.terminal, "process", SimpleNamespace(run=open_terminal))
    assert harness.terminal.run_terminal() == 0
    console = capsys.readouterr().out
    assert console.count("UG_COWORK_STARTUP_RECOVERY ") == 1
    assert valid in console
    assert "must-not-forward" not in console
    assert "overallJourneyVerdict" not in console
    assert "malformed" not in console


@pytest.mark.parametrize(
    ("journey", "first"), [("inference-file", "inference"), ("skill-routing-on", "skill")]
)
@pytest.mark.parametrize("case", ["inference-timeout", "file-passes", "file-timeout"])
def test_shared_terminal_keeps_a_timeout_per_phase(harness, monkeypatch, case, journey, first):
    clock = [0]
    private = None

    def open_terminal(args, **kwargs):
        nonlocal private
        private = Path(args[-1]).parent
        return subprocess.CompletedProcess(args, 0)

    def sleep(seconds):
        clock[0] += seconds
        if case != "inference-timeout" and clock[0] == 6:
            (private / "output.txt").write_text(f"Cowork {first} passed\n")
        if case == "file-passes" and clock[0] == 14:
            (private / "status.txt").write_text("0")

    monkeypatch.setattr(harness.terminal, "process", SimpleNamespace(run=open_terminal))
    monkeypatch.setattr(harness.terminal, "TERMINAL_TIMEOUT_SECONDS", 10)
    monkeypatch.setattr(
        harness.terminal, "time", SimpleNamespace(monotonic=lambda: clock[0], sleep=sleep)
    )
    if case == "file-passes":
        assert harness.terminal.run_terminal(journey) == 0
    else:
        with pytest.raises(RuntimeError, match="did not finish"):
            harness.terminal.run_terminal(journey)
        assert clock[0] == (10 if case == "inference-timeout" else 16)


@pytest.mark.parametrize(
    ("journey", "first", "second"),
    [("inference-file", "inference", "file"), ("skill-routing-on", "skill", "routing-on")],
)
def test_shared_terminal_reports_both_phase_results(
    harness, monkeypatch, capsys, journey, first, second
):
    def open_terminal(args, **kwargs):
        private = Path(args[-1]).parent
        (private / "output.txt").write_text(
            f"Cowork task screen ready\nCowork {first} passed\n"
            f"Cowork task screen ready\nCowork {second} passed\n"
        )
        (private / "status.txt").write_text("0")
        return subprocess.CompletedProcess(args, 0)

    monkeypatch.setattr(harness.terminal, "process", SimpleNamespace(run=open_terminal))
    assert harness.terminal.run_terminal(journey) == 0
    console = capsys.readouterr().out
    assert console.count("Cowork task screen ready") == 2
    assert console.count(f"Cowork {first} passed") == 1
    assert console.count(f"Cowork {second} passed") == 1


@pytest.mark.parametrize(
    ("capability", "first_stage"),
    [
        ("inference-file", "inference"),
        ("skill-routing-on", "skill"),
        ("routing-off", "routing-off"),
        ("mcp", "mcp"),
    ],
)
def test_terminal_wrapper_records_pending_then_post_cleanup_result(
    harness, monkeypatch, capability, first_stage
):
    def open_terminal(args, **kwargs):
        private = Path(args[-1]).parent
        path = harness.terminal.terminal_outcome_path(capability)
        assert json.loads(path.read_text()) == {
            "schemaVersion": 1,
            "capability": capability,
            "passed": False,
            "complete": False,
        }
        (private / "output.txt").write_text(f"Cowork {first_stage} passed\n")
        (private / "status.txt").write_text("0")
        return subprocess.CompletedProcess(args, 0)

    monkeypatch.setattr(harness.terminal, "process", SimpleNamespace(run=open_terminal))
    assert harness.terminal.run_terminal(capability) == 0
    path = harness.terminal.terminal_outcome_path(capability)
    assert path.parent.name == "macos-cowork-evidence"
    assert json.loads(path.read_text()) == {
        "schemaVersion": 1,
        "capability": capability,
        "passed": True,
        "complete": True,
    }


def test_terminal_cleanup_failure_cannot_leave_a_passing_wrapper_result(harness, monkeypatch):
    def native_boundary(args, **kwargs):
        if args[0] == "/bin/ps":
            return subprocess.CompletedProcess(args, 0, stdout="")
        private = Path(args[-1]).parent
        phase = harness.root / "macos-cowork-evidence/routing-off"
        phase.mkdir(parents=True, exist_ok=True)
        (phase / "result.json").write_text(
            json.dumps({"capability": "routing-off", "responseAsserted": True, "passed": True})
        )
        (private / "pid.txt").write_text("1")
        (private / "output.txt").write_text("Cowork routing-off passed\n")
        (private / "status.txt").write_text("0")
        return subprocess.CompletedProcess(args, 0)

    class Observer:
        def start(self):
            pass

        def stop(self):
            pass

    def run(capability, lifecycle):
        return harness.terminal.run_terminal(capability, record_result=False, lifecycle=lifecycle)

    monkeypatch.setattr(harness.terminal, "process", SimpleNamespace(run=native_boundary))
    with pytest.raises(RuntimeError, match="Terminal probe cleanup failed"):
        harness.terminal.run_observed("routing-off", Observer(), run)
    assert (
        json.loads((harness.root / "macos-cowork-evidence/routing-off/result.json").read_text())[
            "passed"
        ]
        is True
    )
    assert json.loads(
        (harness.root / "macos-cowork-evidence/terminal-outcome-routing-off.json").read_text()
    ) == {
        "schemaVersion": 1,
        "capability": "routing-off",
        "passed": False,
        "complete": True,
    }


def test_guest_boot_observer_cleanup_is_part_of_terminal_wrapper_result(harness):
    class Observer:
        def start(self):
            pass

        def stop(self):
            raise OSError("observer cleanup failed")

    with pytest.raises(OSError, match="observer cleanup failed"):
        harness.terminal.run_observed("routing-off", Observer(), lambda _capability, _lifecycle: 0)
    assert json.loads(
        (harness.root / "macos-cowork-evidence/terminal-outcome-routing-off.json").read_text()
    ) == {
        "schemaVersion": 1,
        "capability": "routing-off",
        "passed": False,
        "complete": False,
    }


@pytest.mark.parametrize("capability", ["file", "mcp"])
def test_shared_terminal_timeout_keeps_phase_evidence(harness, monkeypatch, capability):
    clock = [0]
    evidence = harness.root / "macos-cowork-evidence"
    baseline = "préface\n".encode()
    phase = b"phase\n"
    (evidence / "native.log").write_bytes(baseline)

    def open_terminal(args, **kwargs):
        private = Path(args[-1]).parent
        (private / "output.txt").write_text("Cowork inference passed\n")
        (private / "native.log").write_bytes(baseline + phase)
        (private / "native-offset.txt").write_text(str(len(baseline)))
        return subprocess.CompletedProcess(args, 0)

    monkeypatch.setattr(harness.terminal, "process", SimpleNamespace(run=open_terminal))
    monkeypatch.setattr(harness.terminal, "TERMINAL_TIMEOUT_SECONDS", 4)
    monkeypatch.setattr(
        harness.terminal,
        "time",
        SimpleNamespace(
            monotonic=lambda: clock[0],
            sleep=lambda seconds: clock.__setitem__(0, clock[0] + seconds),
        ),
    )
    with pytest.raises(RuntimeError, match="did not finish"):
        harness.terminal.run_terminal(f"inference-{capability}")
    assert (evidence / "native.log").read_bytes() == baseline
    assert (evidence / capability / "native.log").read_text() == "phase\n"
    assert "did not finish" in (evidence / capability / "terminal.txt").read_text()


@pytest.mark.parametrize("retry_attempt", [2, 6])
def test_terminal_cleanup_applies_phase_offset_to_active_retry_log(
    harness, monkeypatch, retry_attempt
):
    private = harness.root / "private"
    private.mkdir()
    first_log = private / "native.log"
    first_log.write_bytes(b"first launch log")
    first_log_size = first_log.stat().st_size
    retry_log = private / f"native-attempt-{retry_attempt}.log"
    prefix = b"recovered skill and routing output before this phase\n"
    suffix = b"routing phase output\n"
    retry_log.write_bytes(prefix + suffix)
    retry_log_size = retry_log.stat().st_size
    (private / "native-log-path.txt").write_text(retry_log.name)
    (private / "native-offset.txt").write_text(str(len(prefix)))
    monkeypatch.setattr(harness.terminal, "stop_process_group", lambda *_args: None)

    errors = harness.terminal.cleanup(private, "", "routing-on")

    evidence = harness.root / "macos-cowork-evidence/routing-on/native.log"
    assert len(prefix) > first_log_size
    assert len(prefix) <= retry_log_size
    assert errors == []
    assert evidence.read_text() == suffix.decode("utf-8")


@pytest.mark.parametrize("offset", [-1, 100])
def test_terminal_cleanup_still_rejects_invalid_offset_for_active_log(harness, monkeypatch, offset):
    private = harness.root / "private"
    private.mkdir()
    (private / "native.log").write_bytes(b"first launch log with other length")
    retry_log = private / "native-attempt-2.log"
    retry_log.write_bytes(b"short retry log")
    (private / "native-log-path.txt").write_text(retry_log.name)
    (private / "native-offset.txt").write_text(str(offset))
    monkeypatch.setattr(harness.terminal, "stop_process_group", lambda *_args: None)

    errors = harness.terminal.cleanup(private, "", "routing-on")

    evidence = harness.root / "macos-cowork-evidence/routing-on"
    assert errors == ["Invalid native log phase offset"]
    assert not (evidence / "native.log").exists()
    assert "Invalid native log phase offset" in (evidence / "terminal.txt").read_text()


def test_terminal_cleanup_rejects_untrusted_active_log_name(harness, monkeypatch):
    private = harness.root / "private"
    private.mkdir()
    (private / "native.log").write_bytes(b"first launch log")
    (private / "native-attempt-2.log").write_bytes(b"retry log")
    (private / "native-log-path.txt").write_text("../native-attempt-2.log")
    (private / "native-offset.txt").write_text("0")
    monkeypatch.setattr(harness.terminal, "stop_process_group", lambda *_args: None)

    errors = harness.terminal.cleanup(private, "", "routing-on")

    evidence = harness.root / "macos-cowork-evidence/routing-on"
    assert errors == ["Invalid native log phase path"]
    assert not (evidence / "native.log").exists()
    assert "Invalid native log phase path" in (evidence / "terminal.txt").read_text()


def test_terminal_cleanup_rejects_attempt_seven_log_name(harness, monkeypatch):
    private = harness.root / "private"
    private.mkdir()
    (private / "native-attempt-7.log").write_bytes(b"out of range")
    (private / "native-log-path.txt").write_text("native-attempt-7.log")
    (private / "native-offset.txt").write_text("0")
    monkeypatch.setattr(harness.terminal, "stop_process_group", lambda *_args: None)

    errors = harness.terminal.cleanup(private, "", "routing-on")

    evidence = harness.root / "macos-cowork-evidence/routing-on"
    assert errors == ["Invalid native log phase path"]
    assert not (evidence / "native.log").exists()


@pytest.mark.parametrize(
    ("schema_version", "attempt_count", "recovered", "accepted"),
    [(1, 2, True, True), (1, 3, False, False), (2, 6, True, True), (2, 7, False, False)],
)
def test_terminal_marker_gate_preserves_versioned_startup_attempt_contract(
    harness, schema_version, attempt_count, recovered, accepted
):
    record = {
        "schemaVersion": schema_version,
        "journeyId": "routing-off",
        "firstStartupOutcome": "failure",
        "firstFailureReason": "native_vm_connection_timeout",
        "finalStartupOutcome": "success",
        "startupAttemptCount": attempt_count,
        "recovered": recovered,
        "complete": True,
    }

    marker = "UG_COWORK_STARTUP_RECOVERY " + json.dumps(record, separators=(",", ":"))

    assert harness.terminal.is_safe_startup_marker(marker) is accepted


def test_terminal_cleanup_rejects_missing_active_log_file(harness, monkeypatch):
    private = harness.root / "private"
    private.mkdir()
    (private / "native.log").write_bytes(b"first launch log")
    (private / "native-log-path.txt").write_text("native-attempt-2.log")
    (private / "native-offset.txt").write_text("0")
    monkeypatch.setattr(harness.terminal, "stop_process_group", lambda *_args: None)

    errors = harness.terminal.cleanup(private, "", "routing-on")

    evidence = harness.root / "macos-cowork-evidence/routing-on"
    assert errors == ["Native log phase file is missing"]
    assert not (evidence / "native.log").exists()
    assert "Native log phase file is missing" in (evidence / "terminal.txt").read_text()


def test_terminal_cleanup_rejects_missing_identity_when_both_launch_logs_exist(
    harness, monkeypatch
):
    private = harness.root / "private"
    private.mkdir()
    (private / "native.log").write_bytes(b"FIRST-A-only\n")
    (private / "native-attempt-2.log").write_bytes(b"RETRY-B-only\n")
    (private / "native-offset.txt").write_text("0")
    monkeypatch.setattr(harness.terminal, "stop_process_group", lambda *_args: None)

    errors = harness.terminal.cleanup(private, "", "routing-on")

    evidence = harness.root / "macos-cowork-evidence/routing-on"
    assert errors == ["Native log phase identity is missing"]
    assert not (evidence / "native.log").exists()
    assert "Native log phase identity is missing" in (evidence / "terminal.txt").read_text()


@pytest.mark.parametrize("source_exists", [False, True])
def test_terminal_cleanup_rejects_corrupt_phase_capture(harness, monkeypatch, source_exists):
    private = harness.root / "private"
    private.mkdir()
    (private / "native-log-path.txt").write_text("native-attempt-2.log")
    (private / "native-offset.txt").write_text("0")
    if source_exists:
        (private / "native-attempt-2.log").write_text("private phase\n")
    (private / "native-log-capture.json").write_text(
        '{"schemaVersion":1,"schemaVersion":1,"logName":"native-attempt-2.log",'
        '"offset":0,"evidenceSha256":"' + "0" * 64 + '"}'
    )
    evidence = harness.root / "macos-cowork-evidence/routing-on"
    evidence.mkdir(parents=True)
    (evidence / "native.log").write_text("captured phase\n")
    monkeypatch.setattr(harness.terminal, "stop_process_group", lambda *_args: None)

    errors = harness.terminal.cleanup(private, "", "routing-on")

    assert errors == ["Invalid native log phase capture"]
    assert (evidence / "native.log").read_text() == "captured phase\n"
    assert "Invalid native log phase capture" in (evidence / "terminal.txt").read_text()


def test_terminal_cleanup_rejects_out_of_range_captured_offset(harness, monkeypatch):
    private = harness.root / "private"
    private.mkdir()
    (private / "native-log-path.txt").write_text("native-attempt-2.log")
    (private / "native-offset.txt").write_text("4")
    evidence = harness.root / "macos-cowork-evidence/routing-on"
    evidence.mkdir(parents=True)
    evidence_log = b"captured phase\n"
    (evidence / "native.log").write_bytes(evidence_log)
    (private / "native-log-capture.json").write_text(
        json.dumps(
            {
                "schemaVersion": 1,
                "logName": "native-attempt-2.log",
                "offset": 4,
                "sourceSize": 3,
                "evidenceSha256": hashlib.sha256(evidence_log).hexdigest(),
            }
        )
    )
    monkeypatch.setattr(harness.terminal, "stop_process_group", lambda *_args: None)

    errors = harness.terminal.cleanup(private, "", "routing-on")

    assert errors == ["Invalid native log phase capture"]
    assert (evidence / "native.log").read_bytes() == evidence_log


@pytest.mark.skipif(os.name != "posix", reason="macOS cleanup uses POSIX process groups")
@pytest.mark.parametrize(
    ("snapshot", "exit_code"),
    [("54321 S\n", 0), ("12345 Z\n12345 Z+\n", 0), ("12345 Z\n", 1)],
)
def test_terminal_denied_signal_preserves_exited_probe_status(
    harness, monkeypatch, snapshot, exit_code
):
    def native_boundary(args, **kwargs):
        if args[0] == "/bin/ps":
            assert args == ["/bin/ps", "-axo", "pgid=,stat="]
            assert kwargs["check"] and kwargs["timeout"] == 10
            return subprocess.CompletedProcess(args, 0, stdout=snapshot)
        private = Path(args[-1]).parent
        (private / "pid.txt").write_text("12345")
        (private / "status.txt").write_text(str(exit_code))
        return subprocess.CompletedProcess(args, 0)

    def denied_signal(group, sig):
        assert group == 12345 and sig == signal.SIGTERM
        raise PermissionError("Cannot signal")

    # Terminal and the macOS signal/inspection boundaries are controlled; cleanup stays real.
    monkeypatch.setattr(harness.terminal, "process", SimpleNamespace(run=native_boundary))
    monkeypatch.setattr(harness.terminal.os, "killpg", denied_signal)
    assert harness.terminal.run_terminal() == exit_code
    assert not list(harness.root.glob("macos-probe-*"))


@pytest.mark.skipif(os.name != "posix", reason="macOS cleanup uses POSIX process groups")
@pytest.mark.parametrize("inspection", ["empty", "malformed", "exit", "timeout"])
def test_denied_group_inspection_fails_closed(harness, monkeypatch, inspection):
    private = harness.root / "private"
    private.mkdir()
    (private / "pid.txt").write_text("12345")
    (private / "status.txt").write_text("0")

    def inspect_group(args, **kwargs):
        if inspection == "timeout":
            raise subprocess.TimeoutExpired(args, kwargs["timeout"])
        if inspection == "exit":
            raise subprocess.CalledProcessError(1, args)
        return subprocess.CompletedProcess(
            args, 0, stdout="" if inspection == "empty" else "malformed"
        )

    def denied_signal(*args):
        raise PermissionError("Cannot signal")

    # Exercise the real cleanup while controlling the platform-only permission failure.
    monkeypatch.setattr(harness.terminal, "process", SimpleNamespace(run=inspect_group))
    monkeypatch.setattr(harness.terminal.os, "killpg", denied_signal)
    errors = harness.terminal.cleanup(private, "")
    assert len(errors) == 1
    assert "Cannot inspect probe process group 12345 after SIGTERM denied" in errors[0]
    assert not private.exists()


@pytest.mark.skipif(os.name != "posix", reason="macOS cleanup uses POSIX process groups")
def test_denied_signal_checks_real_process_group_liveness(harness, monkeypatch):
    private = harness.root / "private"
    private.mkdir()
    child = subprocess.Popen(
        [sys.executable, "-c", "import time; time.sleep(30)"],
        stdin=subprocess.DEVNULL,
        start_new_session=True,
    )
    (private / "pid.txt").write_text(str(child.pid))
    (private / "status.txt").write_text("0")

    def denied_signal(*args):
        raise PermissionError("Cannot signal")

    # Only the permission denial is simulated; ps inspects a real isolated process group.
    monkeypatch.setattr(harness.terminal.os, "killpg", denied_signal)
    try:
        with pytest.raises(RuntimeError, match="denied for live probe process group"):
            harness.terminal.stop_process_group(private)
        child.terminate()
        child.wait(timeout=5)
        harness.terminal.stop_process_group(private)
    finally:
        if child.poll() is None:
            child.kill()
        child.wait(timeout=5)


@pytest.mark.skipif(os.name != "posix", reason="macOS cleanup uses POSIX process groups")
def test_terminal_timeout_stops_process_and_preserves_final_evidence(harness, monkeypatch):
    children = []
    child_code = """
import os
import signal
import sys
from pathlib import Path

sys.path.insert(0, sys.argv[2])
from probe import stop_probe
from diagnostics import ProbeStopped

private = Path(sys.argv[1])
evidence = Path(os.environ['RUNNER_TEMP']) / 'macos-cowork-evidence'
(private / 'pid.txt').write_text(str(os.getpid()))
(private / 'native.log').write_text('native test-bearer')
signal.signal(signal.SIGTERM, stop_probe)
try:
    print('ready', flush=True)
    signal.pause()
except ProbeStopped as exc:
    (private / 'output.txt').write_text(str(exc) + ' test-bearer')
finally:
    signal.signal(signal.SIGTERM, signal.SIG_IGN)
    (evidence / 'result.json').write_text('{"responseAsserted": false}')
    (private / 'status.txt').write_text('1')
"""

    def open_terminal_child(args, **kwargs):
        private = Path(args[-1]).parent
        child = subprocess.Popen(
            [sys.executable, "-c", child_code, str(private), str(SCRIPTS)],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            start_new_session=True,
        )
        children.append(child)
        assert select.select([child.stdout], [], [], 10)[0], "Child did not start"
        assert child.stdout.readline().strip() == "ready"
        return subprocess.CompletedProcess(args, 0)

    # Replace only Terminal.app; use a real isolated process and the probe's signal handler.
    monkeypatch.setattr(harness.terminal, "process", SimpleNamespace(run=open_terminal_child))
    monkeypatch.setattr(harness.terminal, "TERMINAL_TIMEOUT_SECONDS", 0)
    try:
        with pytest.raises(RuntimeError, match="Terminal probe did not finish"):
            harness.terminal.run_terminal()
        assert children[0].wait(timeout=5) == 0
        assert not list(harness.root.glob("macos-probe-*"))
        evidence = harness.root / "macos-cowork-evidence"
        assert json.loads((evidence / "result.json").read_text()) == {"responseAsserted": False}
        assert (evidence / "native.log").read_text() == "native [REDACTED]"
        text = (evidence / "terminal.txt").read_text()
        assert "SIGTERM" in text
        assert "[REDACTED]" in text
        assert "test-bearer" not in text
    finally:
        for child in children:
            if child.poll() is None:
                os.killpg(child.pid, signal.SIGKILL)
            child.communicate(timeout=5)


@pytest.fixture
def tasks(monkeypatch, tmp_path):
    monkeypatch.syspath_prepend(str(SCRIPTS))
    spec = importlib.util.spec_from_file_location("macos_cowork_tasks", SCRIPTS / "tasks.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    monkeypatch.setattr(module.Path, "home", lambda: tmp_path)
    return module


@pytest.mark.parametrize(
    ("reply", "expected_accepted", "expected_stage", "fail_new_task"),
    [
        ("READY", True, None, False),
        ("READY.", True, None, False),
        (" \nREADY.\t ", True, None, False),
        ("READY", True, "ui-newtask", True),
        ("NOT READY", False, "response", False),
        ("READY soon", False, "response", False),
        ("READY..", False, "response", False),
        ("READY. READY", False, "response", False),
        ("READY, extra text", False, "response", False),
        ("[PROMPT_AND_BEARER]", False, "response", False),
        ("[PROMPT_ONLY]", False, "response", False),
    ],
)
def test_startup_probe_accepts_only_ready_with_optional_period_and_records_sanitized_response(
    tasks, tmp_path, monkeypatch, reply, expected_accepted, expected_stage, fail_new_task
):
    session_root = tmp_path / "sessions"
    session_root.mkdir()
    monkeypatch.setenv("DATABRICKS_BEARER", "response-test-token")
    monkeypatch.setattr(tasks, "session_root", lambda: session_root)
    monkeypatch.setattr(
        tasks.time, "sleep", lambda _seconds: pytest.fail("startup reply was not observed")
    )
    events = []
    new_task_page = json.dumps(
        [
            ["AXButton", "New", "", "", "", "1", "0"],
            ["AXWebArea", "New task - Claude", "", "", "", "1", "0"],
        ]
    )

    class Desktop:
        EVIDENCE = tmp_path / "evidence"

        def __init__(self):
            self.EVIDENCE.mkdir()
            self.startup_task = None
            self.saved = {}

        def save(self, name, payload):
            events.append(("save", name))
            self.saved[name] = payload
            if name == "startup-probe-task.json":
                self.startup_task = json.loads(payload)
            if name == "startup-probe-new-task-ui.json":
                assert json.loads(payload) == json.loads(new_task_page)

        def wait_for(self, *_args, **_kwargs):
            events.append(("wait_for", "new-task-page"))
            return new_task_page

        def ui(self, action, label, value=""):
            events.append(("ui", action, label))
            if action == "click" and label == "Start task":
                response = (
                    f"{self.startup_task['prompt']} Bearer response-test-token"
                    if reply == "[PROMPT_AND_BEARER]"
                    else self.startup_task["prompt"]
                    if reply == "[PROMPT_ONLY]"
                    else reply
                )
                transcript = session_root / "org/account/projects/session/startup-probe.jsonl"
                transcript.parent.mkdir(parents=True)
                transcript.write_text(
                    "\n".join(
                        json.dumps(record)
                        for record in (
                            {
                                "message": {
                                    "role": "user",
                                    "content": [
                                        {"type": "text", "text": self.startup_task["prompt"]}
                                    ],
                                }
                            },
                            {
                                "message": {
                                    "role": "assistant",
                                    "model": "claude-haiku-4-5",
                                    "stop_reason": "end_turn",
                                    "content": [{"type": "text", "text": response}],
                                }
                            },
                        )
                    )
                    + "\n"
                )
                future = time.time() + 1
                os.utime(transcript, (future, future))
                events.append(("reply", response))

        def open_cowork(self):
            events.append(("open_cowork",))
            if fail_new_task:
                raise RuntimeError("New task control unavailable")
            return new_task_page

    desktop = Desktop()
    if expected_stage:
        with pytest.raises(tasks.StartupProbeFailure) as raised:
            tasks.run_startup_probe(
                desktop,
                "system.ai.claude-haiku-4-5",
                ["system.ai.claude-haiku-4-5"],
            )
        assert raised.value.stage == expected_stage
        assert isinstance(raised.value.cause, RuntimeError)
        assert ("save", "startup-probe-result.json") not in events
        if expected_stage == "ui-newtask":
            assert ("open_cowork",) in events
    else:
        tasks.run_startup_probe(
            desktop,
            "system.ai.claude-haiku-4-5",
            ["system.ai.claude-haiku-4-5"],
        )
        ready_reply = next(index for index, event in enumerate(events) if event[0] == "reply")
        new_task_click = events.index(("ui", "click", "New"))
        new_task_screen = events.index(("open_cowork",))
        result_saved = events.index(("save", "startup-probe-result.json"))
        assert ready_reply < new_task_click < new_task_screen < result_saved

    response_evidence = json.loads(desktop.saved["startup-probe-response.json"])
    response_text = (
        f"{desktop.startup_task['prompt']} Bearer response-test-token"
        if reply == "[PROMPT_AND_BEARER]"
        else desktop.startup_task["prompt"]
        if reply == "[PROMPT_ONLY]"
        else reply
    )
    expected_excerpt = (
        "[STARTUP PROMPT] Bearer [REDACTED]"
        if reply == "[PROMPT_AND_BEARER]"
        else "[STARTUP PROMPT]"
        if reply == "[PROMPT_ONLY]"
        else reply
    )
    expected_excerpt = expected_excerpt.strip()
    assert response_evidence == {
        "schemaVersion": 1,
        "accepted": expected_accepted,
        "responseLength": len(response_text.strip()),
        "responseExcerpt": expected_excerpt,
        "normalizedResponse": expected_excerpt.removesuffix("."),
    }
    assert desktop.startup_task["prompt"] not in desktop.saved["startup-probe-response.json"]
    assert "response-test-token" not in desktop.saved["startup-probe-response.json"]


@pytest.mark.skipif(os.name != "posix", reason="macOS probe uses POSIX signals")
@pytest.mark.parametrize(
    ("last_attempt", "fail_neutral_probe"),
    [(2, False), (2, True), (6, False), (6, True)],
)
@pytest.mark.parametrize("capability", ["skill", "inference"])
def test_startup_retry_submits_fresh_neutral_task_per_launch_without_replaying_measured_task(
    harness, tasks, monkeypatch, capability, last_attempt, fail_neutral_probe
):
    evidence = harness.probe.BASE_EVIDENCE
    private = harness.root / "private"
    private.mkdir(mode=0o700)
    profile = harness.root / harness.probe.DESKTOP_PROFILE
    profile.parent.mkdir(parents=True)
    profile.write_text(json.dumps({"inferenceModels": [{"name": harness.probe.MODEL}]}))
    (evidence / "configuration.json").write_text(json.dumps({"label": "Claude Haiku 4.5"}))
    session_root = harness.root / "sessions"
    session_root.mkdir()
    monkeypatch.setattr(tasks, "session_root", lambda: session_root)
    monkeypatch.setenv(
        harness.probe.ROUTING_BOOTSTRAP_ENV, "true" if capability == "inference" else "false"
    )

    sidebar = json.dumps([["AXButton", "New", "", "", "", "1", "0"]])
    navigation = json.dumps(
        [
            ["AXButton", "Cowork", "", "", "", "1", "0"],
            ["AXButton", "Scheduled", "", "", "", "1", "0"],
        ]
    )
    task_page = json.dumps([["AXWebArea", "New task - Claude", "", "", "", "1", "0"]])
    composer = json.dumps(
        [
            ["AXWebArea", "New task - Claude", "", "", "", "1", "0"],
            ["AXTextArea", "", "Write your prompt to Claude", "", "", "1", "0"],
            ["AXButton", "", "Start task", "", "", "1", "0"],
        ]
    )
    events = []
    checkpoint_launches = []
    neutral_prompts = []
    arithmetic_submissions = []
    apps = []
    pending_prompt = None
    measured_tasks = []

    class App:
        def __init__(self, number):
            self.number = number
            self.stopped = False

        def poll(self):
            return 0 if self.stopped else None

        def terminate(self):
            self.stopped = True
            events.append(("terminate", self.number))

        def wait(self, **_kwargs):
            return 0

    def launch(*_args, **kwargs):
        number = len(apps) + 1
        events.append(("launch", number))
        kwargs["stdout"].write(f"launch {number}\n")
        app = App(number)
        apps.append(app)
        return app

    def wait_for(labels, **kwargs):
        events.append(("wait-for", labels))
        if "Cowork" in labels:
            return navigation
        if "New" in labels:
            return sidebar
        if kwargs.get("role") == "AXWebArea":
            return task_page
        if kwargs.get("require_all"):
            return composer
        return composer

    def ui(*args, **_kwargs):
        nonlocal pending_prompt
        action, label = args[:2]
        events.append(("ui", action, label))
        if action == "type":
            pending_prompt = args[2]
            if pending_prompt == harness.probe.PROMPT:
                events.append(("measured-inference-type",))
            else:
                neutral_prompts.append(pending_prompt)
                events.append(("startup-probe-type", len(neutral_prompts)))
        elif action == "click" and label == "Start task":
            if pending_prompt == harness.probe.PROMPT:
                arithmetic_submissions.append(pending_prompt)
                events.append(("measured-inference-submit",))
                return "[]"
            if fail_neutral_probe and len(neutral_prompts) == last_attempt:
                raise RuntimeError("startup submission failed")
            transcript_directory = session_root / "org/account/projects/session"
            transcript_directory.mkdir(parents=True, exist_ok=True)
            transcript = transcript_directory / f"probe-{len(neutral_prompts)}.jsonl"
            transcript.write_text(
                "\n".join(
                    json.dumps(record)
                    for record in (
                        {
                            "message": {
                                "role": "user",
                                "content": [{"type": "text", "text": pending_prompt}],
                            }
                        },
                        {
                            "message": {
                                "role": "assistant",
                                "model": harness.probe.MODEL,
                                "stop_reason": "end_turn",
                                "content": [{"type": "text", "text": "READY."}],
                            }
                        },
                    )
                )
                + "\n"
            )
            future = time.time() + 1
            os.utime(transcript, (future, future))
        return "[]"

    def summary(names):
        return {
            "status": "available",
            "launchLogProven": True,
            "truncated": False,
            "eventTypes": names,
            "events": [
                {"at": f"2026-12-10 01:02:{index:02d}", "event": name}
                for index, name in enumerate(names)
            ],
        }

    def wait_for_vm_startup(_log, _checkpoint, app, report, phase, **_kwargs):
        assert _checkpoint["launch"] == app.number
        events.append(("vm-ready", app.number))
        report.setdefault("vmStartupPhases", {})[phase] = {
            "timeline": vm_event_summary(_log, _checkpoint, app)
        }
        if app.number < last_attempt:
            timeout_timeline = summary(["vm_start_beginning", "guest_vsock_timeout"])
            raise harness.probe.NativeGuestStartupTimeout(
                "startup-before-task", timeout_timeline, {}, _checkpoint
            )

    def vm_event_summary(_log, checkpoint, app=None):
        if app is None:
            app = apps[-1]
        assert checkpoint["launch"] == app.number
        if app.number < last_attempt and app.stopped:
            return summary(["vm_start_beginning", "guest_vsock_timeout", "shutdown_started"])
        if app.number < last_attempt:
            return summary(["vm_start_beginning", "guest_vsock_timeout"])
        if app.stopped:
            return summary(["vm_start_beginning", "startup_complete", "shutdown_started"])
        return summary(["vm_start_beginning", "startup_complete"])

    def checkpoint_for_launch(_log):
        launch_number = len(apps) + 1
        checkpoint_launches.append(launch_number)
        events.append(("checkpoint", launch_number))
        return {"status": "checkpointed", "launch": launch_number}

    monkeypatch.setattr(
        harness.probe,
        "sys",
        SimpleNamespace(
            platform="darwin", modules=sys.modules, exception=sys.exception, stderr=sys.stderr
        ),
    )
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: harness.root))
    monkeypatch.setitem(sys.modules, "tasks", tasks)
    monkeypatch.setitem(sys.modules, harness.probe.__name__, harness.probe)
    monkeypatch.setattr(
        harness.probe, "process", SimpleNamespace(popen=launch, run=lambda *_a, **_k: None)
    )
    alarm_calls = []
    monkeypatch.setattr(harness.probe.signal, "alarm", lambda seconds: alarm_calls.append(seconds))
    monkeypatch.setattr(harness.probe, "vm_log_checkpoint_for_launch", checkpoint_for_launch)
    monkeypatch.setattr(harness.probe, "vm_event_summary", vm_event_summary)
    monkeypatch.setattr(harness.probe, "wait_for_vm_startup", wait_for_vm_startup)
    monkeypatch.setattr(
        harness.probe, "stop_desktop_processes", lambda: events.append(("stop-desktop",))
    )
    monkeypatch.setattr(harness.probe, "wait_for", wait_for)
    monkeypatch.setattr(harness.probe, "ui", ui)
    model_selections = []

    def select_model(_snapshot, label):
        events.append(("select-model", label))
        model_selections.append(label)
        return "Model: Claude Haiku 4.5"

    monkeypatch.setattr(harness.probe, "select_model", select_model)
    monkeypatch.setattr(
        tasks,
        "prepare_task",
        lambda capability, _desktop: {
            "capability": capability,
            "platform": "macos",
            "expectedModel": harness.probe.MODEL,
            "expectedFile": str(harness.root / "unused-skill-file"),
        },
    )

    def run_measured_task(_desktop, _task, report, _deadline):
        measured_tasks.append("skill")
        assert report["startupRecovery"]["recovered"] is True
        report["responseAsserted"] = True

    monkeypatch.setattr(tasks, "run_task", run_measured_task)
    monkeypatch.setattr(tasks, "capture_sessions", lambda *_args: None)
    monkeypatch.setattr(harness.probe, "configure", lambda: "Claude Haiku 4.5")

    result = harness.probe.main(
        private, capability, None, None, {} if capability == "inference" else None
    )
    phase_evidence = evidence if capability == "inference" else evidence / capability
    recovery = json.loads((phase_evidence / "startup-recovery-summary.json").read_text())
    attempt_results = [
        json.loads(
            (phase_evidence / f"startup-recovery-attempts/attempt-{number}/result.json").read_text()
        )
        for number in range(1, last_attempt + 1)
    ]

    assert result == (1 if fail_neutral_probe else 0)
    assert recovery["attemptCount"] == last_attempt
    assert checkpoint_launches == list(range(1, last_attempt + 1))
    assert (private / "native-log-path.txt").read_text() == (
        "native-attempt-6.log" if last_attempt == 6 else "native-attempt-2.log"
    )
    assert len(neutral_prompts) == last_attempt
    assert len(set(neutral_prompts)) == last_attempt
    assert len(model_selections) == last_attempt + int(capability == "inference")
    assert alarm_calls == [harness.probe.PROBE_TIMEOUT_SECONDS, 0]
    for number, attempt_result in enumerate(attempt_results, start=1):
        attempt_path = phase_evidence / f"startup-recovery-attempts/attempt-{number}"
        assert (attempt_path / "startup-probe-task.json").is_file()
        if number < last_attempt:
            assert attempt_result["result"] == "guest_vsock_timeout"
            assert attempt_result["taskPassed"] is True
            assert attempt_result["eventTypes"] == ["guest_vsock_timeout", "vm_start_beginning"]
            cleanup_result = json.loads((attempt_path / "cleanup.json").read_text())
            assert cleanup_result["result"] == "confirmed"
        elif fail_neutral_probe:
            assert attempt_result["result"] == "preflight_failure"
            assert attempt_result["taskPassed"] is False
        else:
            assert attempt_result["result"] == "passed"
            assert attempt_result["taskPassed"] is True
        if number > 1:
            launch_index = events.index(("launch", number))
            new_task_index = next(
                index
                for index, event in enumerate(events)
                if index > launch_index and event[:2] == ("ui", "click") and event[2] == "New"
            )
            model_index = next(
                index
                for index, event in enumerate(events)
                if index > new_task_index and event[0] == "select-model"
            )
            submission_index = events.index(("startup-probe-type", number))
            assert launch_index < new_task_index < model_index < submission_index
    stop_indices = [index for index, event in enumerate(events) if event == ("stop-desktop",)]
    next_launch_indices = [
        events.index(("launch", number)) for number in range(2, last_attempt + 1)
    ]
    assert len(stop_indices) == last_attempt - 1
    assert all(
        stop < launch for stop, launch in zip(stop_indices, next_launch_indices, strict=True)
    )
    assert arithmetic_submissions == ([harness.probe.PROMPT] if capability == "inference" else [])
    assert measured_tasks == ([] if fail_neutral_probe or capability == "inference" else ["skill"])
    if fail_neutral_probe:
        failure = json.loads(
            (
                phase_evidence
                / f"startup-recovery-attempts/attempt-{last_attempt}/startup-probe-failure.json"
            ).read_text()
        )
        assert failure["failureStage"] == "ui-newtask"
        assert not (
            phase_evidence
            / f"startup-recovery-attempts/attempt-{last_attempt}/startup-probe-result.json"
        ).exists()
        assert recovery["recovered"] is False
        assert [event for event in events if event[0] == "vm-ready"] == [
            ("vm-ready", number) for number in range(1, last_attempt)
        ]
    else:
        final_result = attempt_results[-1]
        assert final_result["timelineStatus"] == "available"
        assert final_result["launchLogProven"] is True
        assert final_result["nativeTimelineComplete"] is True
        assert final_result["eventTypes"] == ["startup_complete", "vm_start_beginning"]
        assert "launchLogProof" not in final_result
        assert (
            json.loads(
                (
                    phase_evidence
                    / f"startup-recovery-attempts/attempt-{last_attempt}/startup-probe-result.json"
                ).read_text()
            )["passed"]
            is True
        )
        assert recovery["recovered"] is True
        expected_vm_gates = [("vm-ready", number) for number in range(1, last_attempt + 1)]
        if capability == "inference":
            expected_vm_gates.append(("vm-ready", last_attempt))
        assert [event for event in events if event[0] == "vm-ready"] == expected_vm_gates
        if capability == "skill":
            capture = json.loads((private / "native-log-capture.json").read_text())
            final_log = f"native-attempt-{last_attempt}.log"
            assert capture["logName"] == final_log
            assert not (private / final_log).exists()
            assert harness.terminal.cleanup(private, "", "skill") == []
            assert not private.exists()
            assert (phase_evidence / "native.log").read_text() == f"launch {last_attempt}\n"


@pytest.mark.parametrize("capability", ["file", "skill", "mcp", "routing-on", "routing-off"])
def test_prepared_task_prompts_have_distinct_nonces(harness, tasks, monkeypatch, capability):
    profile = harness.root / harness.probe.DESKTOP_PROFILE
    profile.parent.mkdir(parents=True)
    profile.write_text(
        json.dumps(
            {
                "inferenceModels": [{"name": harness.probe.MODEL}],
                "managedMcpServers": [WEB_SEARCH_PROXY],
            }
        )
    )
    account = tasks.session_root() / "org/account"
    account.mkdir(parents=True)
    (account / "cowork_account_settings.json").write_text("{}")
    payload = json.dumps(
        {
            "plugins": [
                {
                    "id": tasks.PLUGIN_ID,
                    "enabled": True,
                    "installPath": str(harness.root / "installed"),
                }
            ]
        }
    )
    # Native CLI/plugin and connector processes are external; task preparation stays real.
    monkeypatch.setattr(tasks.shutil, "which", lambda _: "/installed/claude")
    monkeypatch.setattr(
        tasks,
        "process",
        SimpleNamespace(
            run=lambda args, **kwargs: subprocess.CompletedProcess(
                args, 0, stdout=payload, stderr=""
            )
        ),
    )
    first = tasks.prepare_task(capability, harness.probe)
    second = tasks.prepare_task(capability, harness.probe)
    base = tasks.FIXTURE["prompts"]["routing" if capability.startswith("routing-") else capability]
    for task in (first, second):
        prefix, prompt = task["prompt"].split(". ", 1)
        assert re.fullmatch(r"Task [0-9a-f]{8}", prefix)
        assert prompt == base
        assert not task.get("expected") or task["expected"] not in task["prompt"]
    assert first["prompt"] != second["prompt"]


@pytest.mark.parametrize("enabled", [True, False])
@pytest.mark.parametrize("returncode", [0, 1])
def test_routing_task_uses_cli_controls_without_a_file(
    harness, tasks, monkeypatch, enabled, returncode
):
    profile = harness.root / harness.probe.DESKTOP_PROFILE
    profile.parent.mkdir(parents=True)
    models = [harness.probe.MODEL, "system.ai.claude-sonnet-4-6"]
    profile.write_text(json.dumps({"inferenceModels": [{"name": model} for model in models]}))
    mode = "on" if enabled else "off"

    # The native CLI installation is external; task preparation stays real.
    def configure(args, **kwargs):
        assert args == [str(Path(sys.executable).parent / "ug"), "cowork-smart-routing", mode]
        return subprocess.run(
            [sys.executable, "-c", f"print('test-bearer', end=''); raise SystemExit({returncode})"],
            **kwargs,
        )

    monkeypatch.setattr(tasks, "process", SimpleNamespace(run=configure))
    if returncode:
        with pytest.raises(RuntimeError, match="Could not configure Cowork Smart Routing"):
            tasks.prepare_task(f"routing-{mode}", harness.probe)
        return
    task = tasks.prepare_task(f"routing-{mode}", harness.probe)
    assert task["capability"] == "routing"
    assert task["routingEnabled"] is enabled
    assert task["candidates"] == models
    assert task["parentModel"] == harness.probe.MODEL
    assert task["prompt"].split(". ", 1)[1] == tasks.FIXTURE["prompts"]["routing"]
    assert not {"folder", "expectedFile", "expected"} & task.keys()
    assert not (harness.root / "Documents/CoworkProbe").exists()
    assert (harness.probe.EVIDENCE / "routing-configure.txt").read_text() == "[REDACTED]"


def test_vm_startup_gate_uses_only_current_launch_events(harness):
    log = harness.root / "cowork_vm_node.log"
    log.write_text("2026-12-06 01:00:00 [info] [VM:start] Startup complete\n")
    checkpoint = harness.probe.vm_log_checkpoint(log)
    with log.open("a") as output:
        output.write(
            "2026-12-06 01:01:00 [info] [VM:start] Beginning startup\n"
            "2026-12-06 01:02:00 [info] [VM:steps] guest_ready completed (1ms)\n"
            "2026-12-06 01:03:00 [info] [VM:start] Startup complete\n"
        )
    report = {}

    harness.probe.wait_for_vm_startup(
        log,
        checkpoint,
        SimpleNamespace(poll=lambda: None),
        report,
        "startup-after-routing-task",
    )

    gate = json.loads((harness.probe.EVIDENCE / "vm-startup.json").read_text())[
        "startup-after-routing-task"
    ]
    assert gate["startupState"] == "ready"
    assert [event["event"] for event in gate["timeline"]["events"]] == [
        "vm_start_beginning",
        "guest_ready_completed",
        "startup_complete",
    ]
    assert report["vmStartupPhases"]["startup-after-routing-task"] == gate


def test_vm_startup_gate_exposes_only_checkpointed_native_sixty_second_timeout(harness):
    log = harness.root / "cowork_vm_node.log"
    log.write_text("2026-12-06 01:00:00 [info] old launch\n")
    checkpoint = harness.probe.vm_log_checkpoint(log)
    with log.open("a") as output:
        output.write(
            "2026-12-06 01:00:59 [info] [VM:start] Beginning startup\n"
            "2026-12-06 01:01:00 [info] Connection timeout after 60s\n"
        )
    with pytest.raises(harness.probe.NativeGuestStartupTimeout) as raised:
        harness.probe.wait_for_vm_startup(
            log, checkpoint, SimpleNamespace(poll=lambda: None), {}, "startup-before-task"
        )
    timeout = {
        "result": "guest_vsock_timeout",
        "passed": False,
        "taskPassed": True,
        "failurePhase": "vm_startup",
        "checkpointStatus": raised.value.checkpoint["status"],
        "timelineStatus": raised.value.summary["status"],
        "eventTypes": raised.value.summary["eventTypes"],
        "appAlive": True,
        "timeline": raised.value.summary,
    }
    evidence = harness.probe.startup_attempt_evidence(timeout)
    assert harness.probe.retryable_native_timeout(evidence)
    assert raised.value.summary["eventTypes"] == ["vm_start_beginning", "guest_vsock_timeout"]


def test_missing_vm_log_retry_proof_requires_new_regular_file_and_original_parent(harness):
    checkpoint_clock = {
        "wallBeforeNs": 999_999_900,
        "wallAfterNs": 1_000_000_000,
        "monotonicNs": 5_000_000_000,
    }
    observation_clock = {
        "wallBeforeNs": 1_999_999_900,
        "wallAfterNs": 2_000_000_000,
        "monotonicNs": 6_000_000_000,
    }
    checkpoint = {
        "absenceProof": {
            "checkedAtNs": checkpoint_clock["wallAfterNs"],
            "clockSnapshot": checkpoint_clock,
            "parentDevice": 3,
            "parentInode": 7,
        }
    }
    parent = SimpleNamespace(st_mode=stat.S_IFDIR | 0o755, st_dev=3, st_ino=7)
    opened = SimpleNamespace(
        st_mode=stat.S_IFREG | 0o600,
        st_dev=3,
        st_ino=11,
        st_birthtime_ns=1_500_000_000,
    )
    path = SimpleNamespace(st_mode=stat.S_IFREG | 0o600, st_dev=3, st_ino=11)

    assert harness.probe.vm_log_creation_proof(checkpoint, opened, path, parent, observation_clock)[
        "proven"
    ]
    assert (
        harness.probe.vm_log_creation_proof(
            checkpoint,
            SimpleNamespace(**{**vars(opened), "st_birthtime_ns": 999_999_999}),
            path,
            parent,
            observation_clock,
        )["reason"]
        == "birthtime_before_checkpoint"
    )
    assert (
        harness.probe.vm_log_creation_proof(
            checkpoint,
            SimpleNamespace(**{**vars(opened), "st_birthtime_ns": 2_000_000_001}),
            path,
            parent,
            observation_clock,
        )["reason"]
        == "birthtime_after_observation"
    )
    assert (
        harness.probe.vm_log_creation_proof(
            checkpoint,
            opened,
            path,
            SimpleNamespace(**{**vars(parent), "st_ino": 8}),
            observation_clock,
        )["reason"]
        == "parent_identity_mismatch"
    )
    assert (
        harness.probe.vm_log_creation_proof(
            checkpoint,
            opened,
            SimpleNamespace(**{**vars(path), "st_ino": 12}),
            parent,
            observation_clock,
        )["reason"]
        == "file_identity_mismatch"
    )
    assert (
        harness.probe.vm_log_creation_proof(
            checkpoint,
            SimpleNamespace(**{**vars(opened), "st_mode": stat.S_IFLNK | 0o777}),
            path,
            parent,
            observation_clock,
        )["reason"]
        == "opened_file_not_regular"
    )
    assert (
        harness.probe.vm_log_creation_proof(
            checkpoint,
            SimpleNamespace(st_mode=opened.st_mode, st_dev=3, st_ino=11),
            path,
            parent,
            observation_clock,
        )["reason"]
        == "birthtime_unavailable"
    )
    forward_jump = {
        **observation_clock,
        "wallBeforeNs": 2_999_999_900,
        "wallAfterNs": 3_000_000_000,
    }
    backward_jump = {**observation_clock, "wallBeforeNs": 899_999_900, "wallAfterNs": 900_000_000}
    assert (
        harness.probe.vm_log_creation_proof(checkpoint, opened, path, parent, forward_jump)[
            "reason"
        ]
        == "wall_monotonic_clock_gap"
    )
    assert (
        harness.probe.vm_log_creation_proof(checkpoint, opened, path, parent, backward_jump)[
            "reason"
        ]
        == "wall_clock_rollback"
    )
    assert (
        harness.probe.vm_log_creation_proof(
            {"absenceProof": None}, opened, path, parent, observation_clock
        )["reason"]
        == "checkpoint_absence_unproven"
    )
    assert (
        harness.probe.vm_log_creation_proof(checkpoint, opened, path, parent, None)["reason"]
        == "observation_clock_unavailable"
    )


def test_missing_vm_log_checkpoint_records_absence_before_launch(harness):
    log = harness.root / "cowork_vm_node.log"
    log.parent.mkdir(parents=True, exist_ok=True)
    checkpoint = harness.probe.vm_log_checkpoint(log)

    assert checkpoint["status"] == "missing_at_checkpoint"
    assert checkpoint["offset"] == 0
    assert checkpoint["absenceProofReason"] == "recorded"
    assert (
        checkpoint["absenceProof"]["checkedAtNs"]
        == checkpoint["absenceProof"]["clockSnapshot"]["wallAfterNs"]
    )
    assert checkpoint["absenceProof"]["clockSnapshot"]["monotonicNs"] > 0
    assert checkpoint["absenceProof"]["parentDevice"] == log.parent.stat().st_dev
    assert checkpoint["absenceProof"]["parentInode"] == log.parent.stat().st_ino


def test_vm_log_launch_checkpoint_prepares_parent_without_creating_log(harness):
    log = harness.root / "Library/Logs/Claude-3p/cowork_vm_node.log"
    assert not log.parent.exists()

    checkpoint = harness.probe.vm_log_checkpoint_for_launch(log)

    assert log.parent.is_dir()
    assert not log.exists()
    assert checkpoint["status"] == "missing_at_checkpoint"
    assert checkpoint["absenceProofReason"] == "recorded"
    assert checkpoint["absenceProof"]["parentInode"] == log.parent.stat().st_ino


def test_missing_vm_log_checkpoint_fails_closed_when_clock_snapshot_is_unavailable(
    harness, monkeypatch
):
    log = harness.root / "cowork_vm_node.log"
    log.parent.mkdir(parents=True, exist_ok=True)

    def unavailable_clock():
        raise OSError("clock unavailable")

    monkeypatch.setattr(harness.probe.time, "time_ns", unavailable_clock)
    checkpoint = harness.probe.vm_log_checkpoint(log)

    assert checkpoint["status"] == "missing_at_checkpoint"
    assert checkpoint["absenceProof"] is None


def test_vm_startup_artifact_retains_bounded_log_proof_rejection(harness, monkeypatch):
    log = harness.root / "cowork_vm_node.log"
    log.write_text("2026-12-06 01:01:00 [info] [VM:start] Beginning startup\n")
    checkpoint = {
        "status": "missing_at_checkpoint",
        "offset": 0,
        "prefixHash": "",
        "absenceProof": None,
        "absenceProofReason": "parent_unavailable",
    }
    proof = harness.probe.vm_log_creation_proof(
        checkpoint, rejection_reason="checkpoint_parent_unavailable"
    )
    monkeypatch.setattr(
        harness.probe,
        "vm_log_created_after_missing_checkpoint",
        lambda *_args: proof,
    )

    with pytest.raises(RuntimeError, match="did not complete"):
        harness.probe.wait_for_vm_startup(
            log,
            checkpoint,
            SimpleNamespace(poll=lambda: None),
            {},
            "startup-before-task",
            timeout=0,
        )

    artifact = json.loads((harness.probe.EVIDENCE / "vm-startup.json").read_text())
    retained = artifact["startup-before-task"]["timeline"]["launchLogProof"]
    assert retained == proof
    assert retained["reason"] == "checkpoint_parent_unavailable"
    assert str(harness.root) not in json.dumps(retained)


def test_startup_attempt_artifact_keeps_sanitized_log_proof_operands(harness, tmp_path):
    proof = {
        "status": "rejected",
        "reason": "parent_identity_mismatch",
        "checkpointAbsenceReason": "recorded",
        "checkpointClock": {
            "wallBeforeNs": 1_000_000_000,
            "wallAfterNs": 1_000_000_100,
            "monotonicNs": 2_000_000_000,
        },
        "observationClock": {
            "wallBeforeNs": 2_000_000_000,
            "wallAfterNs": 2_000_000_100,
            "monotonicNs": 3_000_000_000,
        },
        "checkedAtNs": 1_000_000_100,
        "birthtimeNs": 1_500_000_000,
        "expectedParentDevice": 3,
        "expectedParentInode": 7,
        "observedParentDevice": 3,
        "observedParentInode": 8,
        "parentIsDirectory": True,
        "openedFileDevice": 3,
        "openedFileInode": 11,
        "openedFileIsRegular": True,
        "pathFileDevice": 3,
        "pathFileInode": 11,
        "pathFileIsRegular": True,
        "proven": False,
        "path": str(tmp_path),
    }
    summary = harness.probe.run_startup_recovery(
        lambda *_args: {
            "result": "startup_evidence_failure",
            "failurePhase": "vm_startup",
            "launchLogProof": proof,
        },
        lambda *_args: pytest.fail("unproven log creation must not trigger retry"),
        tmp_path / "attempts",
    )

    retained = summary["attempts"][0]["launchLogProof"]
    artifact = json.loads((tmp_path / "attempts/attempt-1/result.json").read_text())[
        "launchLogProof"
    ]
    assert retained == artifact
    assert retained["reason"] == "parent_identity_mismatch"
    assert retained["expectedParentInode"] == 7
    assert retained["observedParentInode"] == 8
    assert str(tmp_path) not in json.dumps(retained)
    assert "path" not in retained
    assert summary["attemptCount"] == 1


def test_native_startup_recovery_controller_retries_only_exact_current_launch_timeout(
    harness, tmp_path
):
    def timeline(*events, truncated=False):
        return {
            "status": "available",
            "truncated": truncated,
            "events": [
                {"at": f"2026-12-09 21:07:{index:02d}", "event": event}
                for index, event in enumerate(events)
            ],
        }

    timeout = {
        "result": "guest_vsock_timeout",
        "passed": False,
        "taskPassed": True,
        "failurePhase": "vm_startup",
        "checkpointStatus": "checkpointed",
        "timelineStatus": "available",
        "eventTypes": ["vm_start_beginning", "guest_vsock_timeout"],
        "appAlive": True,
        "timeline": timeline("vm_start_beginning", "guest_vsock_timeout"),
    }
    cascade = {
        **timeout,
        "eventTypes": [
            "vm_start_beginning",
            "guest_vsock_timeout",
            "startup_failed",
            "auto_reinstall",
        ],
        "timeline": timeline(
            "vm_start_beginning",
            "guest_vsock_timeout",
            "startup_failed",
            "auto_reinstall",
        ),
    }
    cascade_cleanup = {
        "passed": True,
        "result": "confirmed",
        "timeline": timeline(
            "vm_start_beginning",
            "guest_vsock_timeout",
            "startup_failed",
            "auto_reinstall",
            "shutdown_started",
        ),
    }
    cases = [
        (
            "recovered",
            timeout,
            {"passed": True, "result": "confirmed"},
            {"result": "passed", "passed": True},
            2,
            True,
        ),
        ("second-timeout", timeout, {"passed": True, "result": "confirmed"}, timeout, 6, False),
        (
            "assertion",
            {**timeout, "result": "assertion_failure", "failurePhase": "routing_assertion"},
            {"passed": True, "result": "confirmed"},
            {"result": "passed", "passed": True},
            1,
            False,
        ),
        (
            "stale",
            {**timeout, "checkpointStatus": "rotated"},
            {"passed": True, "result": "confirmed"},
            {"result": "passed", "passed": True},
            1,
            False,
        ),
        (
            "missing",
            {**timeout, "checkpointStatus": "missing_at_checkpoint"},
            {"passed": True, "result": "confirmed"},
            {"result": "passed", "passed": True},
            1,
            False,
        ),
        (
            "missing-proven",
            {
                **timeout,
                "checkpointStatus": "missing_at_checkpoint",
                "launchLogProven": True,
            },
            {"passed": True, "result": "confirmed"},
            {"result": "passed", "passed": True},
            2,
            True,
        ),
        (
            "timeout-reinstall-cascade",
            cascade,
            cascade_cleanup,
            {"result": "passed", "passed": True},
            2,
            True,
        ),
        (
            "cascade-cleanup-failure",
            cascade,
            {"passed": False, "result": "vm_cleanup_unconfirmed"},
            {"result": "passed", "passed": True},
            1,
            False,
        ),
        (
            "cascade-second-failure",
            cascade,
            cascade_cleanup,
            cascade,
            6,
            False,
        ),
        (
            "preexisting-startup-failure",
            {
                **timeout,
                "eventTypes": ["vm_start_beginning", "startup_failed", "guest_vsock_timeout"],
                "timeline": timeline("vm_start_beginning", "startup_failed", "guest_vsock_timeout"),
            },
            {"passed": True, "result": "confirmed"},
            {"result": "passed", "passed": True},
            1,
            False,
        ),
        (
            "unrelated-auto-reinstall",
            {
                **timeout,
                "eventTypes": ["vm_start_beginning", "guest_vsock_timeout", "auto_reinstall"],
                "timeline": timeline("vm_start_beginning", "guest_vsock_timeout", "auto_reinstall"),
            },
            {"passed": True, "result": "confirmed"},
            {"result": "passed", "passed": True},
            1,
            False,
        ),
        (
            "new-vm-start-after-cascade",
            {
                **cascade,
                "eventTypes": [*cascade["eventTypes"], "vm_start_beginning"],
                "timeline": timeline(
                    "vm_start_beginning",
                    "guest_vsock_timeout",
                    "startup_failed",
                    "auto_reinstall",
                    "vm_start_beginning",
                ),
            },
            {"passed": True, "result": "confirmed"},
            {"result": "passed", "passed": True},
            1,
            False,
        ),
        (
            "startup-completed-before-timeout",
            {
                **timeout,
                "eventTypes": ["vm_start_beginning", "startup_complete", "guest_vsock_timeout"],
                "timeline": timeline(
                    "vm_start_beginning", "startup_complete", "guest_vsock_timeout"
                ),
            },
            {"passed": True, "result": "confirmed"},
            {"result": "passed", "passed": True},
            1,
            False,
        ),
        (
            "truncated-native-timeline",
            {
                **timeout,
                "timeline": timeline("vm_start_beginning", "guest_vsock_timeout", truncated=True),
            },
            {"passed": True, "result": "confirmed"},
            {"result": "passed", "passed": True},
            1,
            False,
        ),
        (
            "cleanup-failure",
            timeout,
            {"passed": False, "result": "vm_cleanup_unconfirmed"},
            {"result": "passed", "passed": True},
            1,
            False,
        ),
        (
            "not-completed",
            {**timeout, "taskPassed": False},
            {"passed": True, "result": "confirmed"},
            {"result": "passed", "passed": True},
            1,
            False,
        ),
        (
            "app-exited",
            {**timeout, "appAlive": False},
            {"passed": True, "result": "confirmed"},
            {"result": "passed", "passed": True},
            1,
            False,
        ),
    ]
    for name, first, cleanup_result, second, expected_count, recovered in cases:
        evidence = tmp_path / name
        calls = []

        def attempt(number, directory, *, calls=calls, first=first, second=second):
            calls.append(("attempt", number))
            (directory / "external-ui-evidence.txt").write_text(f"attempt {number}")
            return first if number == 1 else second

        def cleanup(result, directory, *, calls=calls, cleanup_result=cleanup_result):
            calls.append(("cleanup", result["result"]))
            (directory / "stop-reap-vm-cleanup.txt").write_text(cleanup_result["result"])
            return cleanup_result

        summary = harness.probe.run_startup_recovery(attempt, cleanup, evidence)
        assert summary["attemptCount"] == expected_count, name
        assert summary["recovered"] is recovered, name
        assert len([call for call in calls if call[0] == "attempt"]) == expected_count, name
        for number in range(1, expected_count + 1):
            assert (evidence / f"attempt-{number}/external-ui-evidence.txt").read_text() == (
                f"attempt {number}"
            )
        assert not (evidence / f"attempt-{expected_count + 1}").exists()
        expected_cleanups = (
            expected_count
            if name in {"cleanup-failure", "cascade-cleanup-failure"}
            else expected_count - 1
            if harness.probe.retryable_native_timeout(harness.probe.startup_attempt_evidence(first))
            else 0
        )
        assert len([call for call in calls if call[0] == "cleanup"]) == expected_cleanups
        if name == "cleanup-failure":
            assert summary["lastResult"] == "cleanup_failure"
            assert not any(call[0] == "attempt" and call[1] == 2 for call in calls)
        if name == "second-timeout":
            assert summary["lastResult"] == "guest_vsock_timeout"
            assert not any(call[0] == "attempt" and call[1] == 7 for call in calls)
        if name == "timeout-reinstall-cascade":
            first = json.loads((evidence / "attempt-1/result.json").read_text())
            cleanup_artifact = json.loads((evidence / "attempt-1/cleanup.json").read_text())
            assert [item["event"] for item in first["nativeEvents"][-3:]] == [
                "guest_vsock_timeout",
                "startup_failed",
                "auto_reinstall",
            ]
            assert [item["event"] for item in cleanup_artifact["nativeEvents"][-1:]] == [
                "shutdown_started"
            ]
        if name == "cascade-second-failure":
            assert not any(call[0] == "attempt" and call[1] == 7 for call in calls)


@pytest.mark.parametrize("success_at", range(1, 7))
def test_native_startup_recovery_can_pass_at_each_bounded_launch(harness, tmp_path, success_at):
    launches = []
    cleanups = []

    def attempt(number, _directory):
        launches.append(number)
        if number == success_at:
            return {"result": "passed", "passed": True}
        return {
            "result": "guest_vsock_timeout",
            "passed": False,
            "taskPassed": True,
            "failurePhase": "vm_startup",
            "checkpointStatus": "checkpointed",
            "timelineStatus": "available",
            "launchLogProven": True,
            "eventTypes": ["vm_start_beginning", "guest_vsock_timeout"],
            "appAlive": True,
            "timeline": {
                "status": "available",
                "truncated": False,
                "events": [
                    {"at": "2026-12-10 01:02:00", "event": "vm_start_beginning"},
                    {"at": "2026-12-10 01:03:00", "event": "guest_vsock_timeout"},
                ],
            },
        }

    def cleanup(_result, directory):
        cleanups.append(directory.name)
        return {"passed": True, "result": "confirmed"}

    evidence = tmp_path / f"success-at-{success_at}"
    summary = harness.probe.run_startup_recovery(attempt, cleanup, evidence)

    assert launches == list(range(1, success_at + 1))
    assert cleanups == [f"attempt-{number}" for number in range(1, success_at)]
    assert summary["attemptCount"] == success_at
    assert summary["recovered"] is (success_at > 1)
    assert summary["lastResult"] == "passed"
    for number in range(1, success_at + 1):
        assert (evidence / f"attempt-{number}/result.json").is_file()
    assert not (evidence / f"attempt-{success_at + 1}").exists()


def test_native_startup_recovery_controller_does_not_retry_generic_attempt_errors(
    harness, tmp_path
):
    calls = []

    def attempt(number, _directory):
        calls.append(number)
        if number == 1:
            raise RuntimeError("generic UI timeout")
        return {"result": "passed", "passed": True}

    summary = harness.probe.run_startup_recovery(
        attempt, lambda *_: pytest.fail("generic UI error must not trigger cleanup"), tmp_path
    )
    assert calls == [1]
    assert summary["attemptCount"] == 1
    assert summary["lastResult"] == "attempt_error"


@pytest.mark.parametrize(
    ("attempt_fields", "expected"),
    [
        (
            {},
            {
                "timelineStatus": None,
                "launchLogProven": False,
                "nativeTimelineComplete": False,
                "nativeEvents": [],
            },
        ),
        (
            {
                "timelineStatus": "unknown",
                "launchLogProven": False,
                "timeline": {
                    "status": "unknown",
                    "launchLogProven": False,
                    "truncated": True,
                    "eventTypes": [],
                    "events": [],
                },
            },
            {
                "timelineStatus": "unknown",
                "launchLogProven": False,
                "nativeTimelineComplete": False,
                "nativeEvents": [],
            },
        ),
        (
            {
                "timelineStatus": "available",
                "launchLogProven": False,
                "eventTypes": ["startup_complete"],
                "timeline": {
                    "status": "available",
                    "launchLogProven": False,
                    "truncated": False,
                    "eventTypes": ["startup_complete"],
                    "events": [{"at": "2026-12-10 01:02:03", "event": "startup_complete"}],
                },
            },
            {
                "timelineStatus": "available",
                "launchLogProven": False,
                "nativeTimelineComplete": True,
                "nativeEvents": [{"at": "2026-12-10 01:02:03", "event": "startup_complete"}],
            },
        ),
    ],
    ids=["missing-timeline", "unknown-timeline", "available-but-unproven"],
)
def test_startup_recovery_controller_preserves_unknown_and_unproven_success_evidence(
    harness, tmp_path, attempt_fields, expected
):
    """A successful attempt verdict must not fill in absent or unproven VM evidence."""
    summary = harness.probe.run_startup_recovery(
        lambda *_args: {
            "result": "passed",
            "passed": True,
            "taskPassed": True,
            **attempt_fields,
        },
        lambda *_args: pytest.fail("successful startup must not run retry cleanup"),
        tmp_path,
    )

    result = json.loads((tmp_path / "attempt-1/result.json").read_text())
    assert summary["lastResult"] == "passed"
    assert result["passed"] is True
    for field, value in expected.items():
        assert result[field] == value
    assert "launchLogProof" not in result


def test_vm_retry_cleanup_requires_proven_cascade_and_ordered_shutdown(harness):
    def summary(events, *, proven=True, truncated=False):
        return {
            "status": "available",
            "launchLogProven": proven,
            "truncated": truncated,
            "events": [
                {"at": f"2026-12-09 21:07:{index:02d}", "event": event}
                for index, event in enumerate(events)
            ],
        }

    before_names = [
        "vm_start_beginning",
        "guest_vsock_timeout",
        "startup_failed",
        "auto_reinstall",
    ]
    before = summary(before_names)
    confirmed = summary([*before_names, "shutdown_started"])

    assert harness.probe.vm_retry_cleanup_confirmed(before, confirmed)
    assert not harness.probe.vm_retry_cleanup_confirmed(before, summary(before_names))
    assert not harness.probe.vm_retry_cleanup_confirmed(
        before,
        summary([*before_names, "vm_start_beginning", "shutdown_started"]),
    )
    assert not harness.probe.vm_retry_cleanup_confirmed(before, summary(before_names, proven=False))
    assert not harness.probe.vm_retry_cleanup_confirmed(
        before, summary([*before_names, "shutdown_started"], truncated=True)
    )


def test_startup_marker_contract_keeps_only_startup_outcomes(harness, capsys):
    summary = {
        "attemptCount": 2,
        "firstAttemptPassed": False,
        "recovered": True,
        "lastResult": "passed",
        "attempts": [
            {"result": "guest_vsock_timeout", "launchLogProven": True},
            {"result": "passed"},
        ],
    }
    harness.probe.emit_startup_recovery_marker("inference-file", summary)
    marker_line = capsys.readouterr().out.strip()
    assert marker_line.startswith("UG_COWORK_STARTUP_RECOVERY ")
    record = json.loads(marker_line.removeprefix("UG_COWORK_STARTUP_RECOVERY "))
    assert record == {
        "schemaVersion": 2,
        "journeyId": "inference-file",
        "firstStartupOutcome": "failure",
        "firstFailureReason": "native_vm_connection_timeout",
        "finalStartupOutcome": "success",
        "startupAttemptCount": 2,
        "recovered": True,
        "complete": True,
    }
    retained = json.loads((harness.probe.BASE_EVIDENCE / "startup-recovery.json").read_text())
    assert retained == {"schemaVersion": 1, "journeys": [record]}
    assert harness.terminal.is_safe_startup_marker(marker_line)
    harness.probe.emit_startup_recovery_marker("inference-file", summary)
    assert (
        len(
            json.loads((harness.probe.BASE_EVIDENCE / "startup-recovery.json").read_text())[
                "journeys"
            ]
        )
        == 1
    )


def test_startup_marker_does_not_attribute_unproven_timeout_to_native_vm(harness):
    summary = {
        "attemptCount": 1,
        "lastResult": "guest_vsock_timeout",
        "attempts": [{"result": "guest_vsock_timeout", "launchLogProven": False}],
    }

    record = harness.probe.startup_marker_record("routing-off", summary)

    assert record["firstFailureReason"] == "other"
    assert record["recovered"] is False


def test_startup_marker_does_not_call_other_startup_failures_recovered(harness):
    summary = {
        "attemptCount": 2,
        "firstAttemptPassed": False,
        "recovered": True,
        "lastResult": "passed",
        "attempts": [
            {"result": "startup_evidence_failure"},
            {"result": "passed"},
        ],
    }
    record = harness.probe.startup_marker_record("routing-off", summary)
    assert record["firstStartupOutcome"] == "failure"
    assert record["firstFailureReason"] == "other"
    assert record["recovered"] is False


def test_startup_marker_uses_schema_two_for_six_launch_recovery(harness):
    summary = {
        "attemptCount": 6,
        "lastResult": "passed",
        "attempts": [
            {"result": "guest_vsock_timeout", "launchLogProven": True},
            *({"result": "guest_vsock_timeout"} for _ in range(4)),
            {"result": "passed"},
        ],
    }

    record = harness.probe.startup_marker_record("routing-off", summary)

    assert record == {
        "schemaVersion": 2,
        "journeyId": "routing-off",
        "firstStartupOutcome": "failure",
        "firstFailureReason": "native_vm_connection_timeout",
        "finalStartupOutcome": "success",
        "startupAttemptCount": 6,
        "recovered": True,
        "complete": True,
    }
    assert harness.terminal.valid_startup_record(record)


def test_six_launch_recovery_flows_from_controller_through_study_verdict(
    harness, monkeypatch, tmp_path, capsys
):
    from scripts.cowork_startup_study import summarize as summarize_study

    evidence = tmp_path / "macos-cowork-evidence"
    monkeypatch.setattr(harness.probe, "BASE_EVIDENCE", evidence)

    def timeline(*events):
        return {
            "status": "available",
            "truncated": False,
            "events": [
                {"at": f"2026-12-10 01:02:{index:02d}", "event": event}
                for index, event in enumerate(events)
            ],
        }

    def attempt(number, _directory):
        if number == 6:
            return {"result": "passed", "passed": True}
        return {
            "result": "guest_vsock_timeout",
            "passed": False,
            "taskPassed": True,
            "failurePhase": "vm_startup",
            "checkpointStatus": "checkpointed",
            "timelineStatus": "available",
            "launchLogProven": True,
            "eventTypes": ["vm_start_beginning", "guest_vsock_timeout"],
            "appAlive": True,
            "timeline": timeline("vm_start_beginning", "guest_vsock_timeout"),
        }

    def cleanup(_result, _directory):
        return {
            "passed": True,
            "result": "confirmed",
            "eventTypes": ["shutdown_started"],
            "timeline": timeline("vm_start_beginning", "guest_vsock_timeout", "shutdown_started"),
        }

    summary = harness.probe.run_startup_recovery(
        attempt, cleanup, evidence / "startup-recovery-attempts"
    )
    journey_ids = ("inference-file", "skill-routing-on", "routing-off")
    records = []
    for journey_id in journey_ids:
        harness.probe.emit_startup_recovery_marker(journey_id, summary)
        marker_line = capsys.readouterr().out.strip()
        records.append(json.loads(marker_line.removeprefix("UG_COWORK_STARTUP_RECOVERY ")))

    assert summary["attemptCount"] == 6
    assert summary["recovered"] is True
    assert all(record["schemaVersion"] == 2 for record in records)
    assert all(record["startupAttemptCount"] == 6 for record in records)
    assert json.loads((evidence / "startup-recovery.json").read_text()) == {
        "schemaVersion": 1,
        "journeys": records,
    }
    assert len(list((evidence / "startup-recovery-attempts").glob("attempt-*/cleanup.json"))) == 5

    phase_reports = {
        "result.json": {"responseAsserted": True},
        "file/result.json": {"responseAsserted": True, "passed": True},
        "skill/result.json": {"responseAsserted": True, "passed": True},
        "routing-on/result.json": {"responseAsserted": True, "passed": True},
        "routing-off/result.json": {"responseAsserted": True, "passed": True},
        "mcp/result.json": {"responseAsserted": True, "passed": True},
    }
    for name, result in phase_reports.items():
        path = evidence / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(result))
    (evidence / "version.txt").write_text("4.23118.0\n")
    for capability in ("inference-file", "skill-routing-on", "routing-off", "mcp"):
        (evidence / f"terminal-outcome-{capability}.json").write_text(
            json.dumps(
                {
                    "schemaVersion": 1,
                    "capability": capability,
                    "passed": True,
                    "complete": True,
                }
            )
        )

    verdict = summarize_study(
        evidence, sample=1, source_sha="a" * 40, run_id="123", native_outcome="success"
    )

    assert verdict["passed"] is True, verdict["errors"]
    assert verdict["startupJourneys"] == records
    assert verdict["recoveredStartups"] == 3


@pytest.mark.parametrize("failure", [False, True])
def test_vm_startup_gate_checks_events_omitted_from_long_timeline(harness, failure):
    log = harness.root / "cowork_vm_node.log"
    log.write_text("pre-launch log content\n")
    checkpoint = harness.probe.vm_log_checkpoint(log)
    prefix = "2026-12-06 01:02:03 [info] "
    wait = prefix + "Still waiting for guest connection...\n"
    middle = "[VM:start] Startup failed" if failure else "[VM:start] Startup complete"
    with log.open("a") as output:
        output.write(wait * 40 + prefix + middle + "\n" + wait * 40)
    app = SimpleNamespace(poll=lambda: None)
    if failure:
        with pytest.raises(RuntimeError, match="startup failed"):
            harness.probe.wait_for_vm_startup(log, checkpoint, app, {}, "routing", timeout=0)
    else:
        harness.probe.wait_for_vm_startup(log, checkpoint, app, {}, "routing", timeout=0)
    with log.open("a") as output:
        output.write(prefix + "[VM:shutdown] App quit, stopping VM\n")
    summary = harness.probe.vm_event_summary(log, checkpoint)
    assert summary["truncated"]
    error = harness.probe.vm_startup_cleanup_error(summary)
    assert error == ("VM startup failed before Desktop shutdown" if failure else None)


def test_unproven_missing_log_timeout_is_not_reported_as_native_timeout(harness):
    log = harness.root / "cowork_vm_node.log"
    log.parent.mkdir(parents=True, exist_ok=True)
    checkpoint = {
        "status": "missing_at_checkpoint",
        "offset": 0,
        "prefixHash": "",
        "absenceProof": None,
    }
    log.write_text("2026-12-06 01:01:00 [info] Connection timeout after 60s\n")

    with pytest.raises(RuntimeError, match="could not be attributed to the current launch"):
        harness.probe.wait_for_vm_startup(
            log, checkpoint, SimpleNamespace(poll=lambda: None), {}, "startup-before-task"
        )


def test_startup_probe_failure_evidence_keeps_stage_and_redacts_prompt_and_bearer(
    harness, monkeypatch
):
    prompt = "Startup probe a1b2c3d4. Reply with only READY. Do not use tools or delegate."
    evidence = harness.probe.EVIDENCE
    (evidence / "startup-probe-task.json").write_text(json.dumps({"prompt": prompt}))
    monkeypatch.setenv("DATABRICKS_BEARER", "sensitive-test-token")
    error = SimpleNamespace(
        stage="ui-newtask",
        cause=RuntimeError(f"UI transition failed for {prompt}; Bearer sensitive-test-token"),
    )

    failure = harness.probe.startup_probe_failure_evidence(error)
    harness.probe.save("startup-probe-failure.json", json.dumps(failure))
    artifact = (evidence / "startup-probe-failure.json").read_text()

    assert failure == {
        "stage": "startup_probe",
        "failureStage": "ui-newtask",
        "exceptionType": "RuntimeError",
        "detail": "UI transition failed for [STARTUP PROMPT]; Bearer [REDACTED]",
    }
    assert prompt not in artifact
    assert "sensitive-test-token" not in artifact


@pytest.mark.parametrize(
    ("condition", "markers", "expected_error"),
    [
        ("startup-failed", ["[VM:start] Startup failed"], "startup failed"),
        ("timeout", [], "did not complete"),
        (
            "reinstall",
            ["[VM:start] Auto-reinstalling workspace after startup failure"],
            "startup failed",
        ),
        ("shutdown", ["[VM:shutdown] App quit, stopping VM"], "startup failed"),
        ("exited", [], "Desktop exited"),
        ("rotated", [], "evidence is incomplete"),
    ],
)
def test_vm_startup_gate_rejects_failure_or_incomplete_current_launch(
    harness, monkeypatch, condition, markers, expected_error
):
    log = harness.root / "cowork_vm_node.log"
    log.write_text("old log\n")
    checkpoint = harness.probe.vm_log_checkpoint(log)
    if condition == "rotated":
        log.write_text("rotated log\n")
    else:
        with log.open("a") as output:
            for marker in markers:
                output.write(f"2026-12-06 01:02:03 [info] {marker}\n")
    now = [0.0]
    monkeypatch.setattr(
        harness.probe,
        "time",
        SimpleNamespace(
            monotonic=lambda: now[0],
            sleep=lambda seconds: now.__setitem__(0, now[0] + seconds),
        ),
    )
    app = SimpleNamespace(poll=lambda: 0 if condition == "exited" else None)
    with pytest.raises(RuntimeError, match=expected_error):
        harness.probe.wait_for_vm_startup(
            log, checkpoint, app, {}, "startup-after-routing-task", timeout=1
        )
    if condition == "timeout":
        assert now[0] == 1
    assert (harness.probe.EVIDENCE / "vm-startup.json").exists()


@pytest.mark.parametrize("shutdown_seconds", [2, None])
def test_desktop_shutdown_reaps_graceful_and_stuck_apps(harness, shutdown_seconds):
    forced_exit_code = -9

    class App:
        termination_requested = False
        killed = False
        reaped = False

        def terminate(self):
            self.termination_requested = True

        def wait(self, *, timeout):
            assert self.termination_requested
            if not self.killed and (shutdown_seconds is None or shutdown_seconds > timeout):
                raise subprocess.TimeoutExpired("Claude", timeout)
            self.reaped = True

        def kill(self):
            self.killed = True

        def poll(self):
            assert self.reaped
            return forced_exit_code if self.killed else 0

    app = App()
    assert harness.probe.stop_app(app) == (forced_exit_code if shutdown_seconds is None else 0)
    assert app.killed is (shutdown_seconds is None)
    assert app.reaped


@pytest.mark.skipif(os.name != "posix", reason="macOS probe uses POSIX signals")
@pytest.mark.parametrize(
    ("failure", "expected_error"),
    [
        (None, None),
        ("startup_failure", "startup failed"),
        ("recheck_race", "startup failed"),
        ("missing_shutdown", "shutdown were not both recorded"),
    ],
)
def test_routing_bootstrap_gates_baseline_startup_through_intentional_close(
    harness, tasks, monkeypatch, failure, expected_error
):
    private = harness.root / "private"
    private.mkdir(mode=0o700)
    log = harness.root / harness.probe.VM_LOG
    log.parent.mkdir(parents=True)
    log.write_text("2026-12-06 00:59:00 [info] [VM:start] Startup complete\n")
    events = []

    class App:
        stopped = False

        def terminate(self):
            events.append("stop-app")
            self.stopped = True
            if failure != "missing_shutdown":
                with log.open("a") as output:
                    output.write("2026-12-06 01:04:00 [info] [VM:shutdown] App quit, stopping VM\n")

        def wait(self, **_kwargs):
            return 0

        def poll(self):
            return 0 if self.stopped else None

    app = App()
    response_snapshot = json.dumps(
        [
            ["AXStaticText", "", "Claude responded: 48213", "", "", "1", "0"],
            ["AXStaticText", "", "Claude finished the response", "", "", "1", "0"],
        ]
    )

    def wait_for(label, **_kwargs):
        if label == ("Claude responded: 48213", "Claude finished the response"):
            events.append("baseline-response")
            with log.open("a") as output:
                if failure == "startup_failure":
                    output.write("2026-12-06 01:02:00 [info] [VM:start] Startup failed\n")
                else:
                    output.write(
                        "2026-12-06 01:01:00 [info] [VM:start] Beginning startup\n"
                        "2026-12-06 01:02:00 [info] [VM:start] Startup complete\n"
                    )
            return response_snapshot
        return "[]"

    actual_wait_for_startup = harness.probe.wait_for_vm_startup

    def wait_for_startup(log_path, checkpoint, current_app, report, phase, **kwargs):
        events.append(phase)
        result = actual_wait_for_startup(log_path, checkpoint, current_app, report, phase, **kwargs)
        if failure == "recheck_race" and phase == "startup-before-stop":
            with log.open("a") as output:
                output.write("2026-12-06 01:03:00 [info] [VM:start] Startup failed\n")
        return result

    actual_cleanup_check = harness.probe.vm_startup_cleanup_error

    def check_cleanup(summary):
        events.append("verify-cleanup")
        return actual_cleanup_check(summary)

    monkeypatch.setenv(harness.probe.ROUTING_BOOTSTRAP_ENV, "true")
    monkeypatch.setattr(
        harness.probe, "sys", SimpleNamespace(platform="darwin", modules=sys.modules)
    )
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: harness.root))
    monkeypatch.setitem(sys.modules, harness.probe.__name__, harness.probe)
    monkeypatch.setitem(sys.modules, "tasks", tasks)
    monkeypatch.setattr(harness.probe, "configure", lambda: "model")
    monkeypatch.setattr(harness.probe, "open_cowork", lambda: "[]")
    monkeypatch.setattr(harness.probe, "select_model", lambda *_args: "model")
    monkeypatch.setattr(tasks, "new_task", lambda *_args: "[]")
    monkeypatch.setattr(tasks, "run_startup_probe", lambda *_args: None)
    monkeypatch.setattr(harness.probe, "wait_for", wait_for)
    monkeypatch.setattr(harness.probe, "ui", lambda *_args, **_kwargs: "[]")
    monkeypatch.setattr(harness.probe, "wait_for_vm_startup", wait_for_startup)
    monkeypatch.setattr(harness.probe, "vm_startup_cleanup_error", check_cleanup)
    monkeypatch.setattr(
        harness.probe,
        "process",
        SimpleNamespace(
            popen=lambda *_args, **_kwargs: app,
            run=lambda args, **_kwargs: subprocess.CompletedProcess(args, 0),
        ),
    )

    result = harness.probe.main(private)

    report = json.loads((harness.probe.EVIDENCE / "result.json").read_text())
    if expected_error:
        diagnostic = " ".join(
            str(value)
            for value in (
                report.get("error"),
                report.get("vmStartupRecheckError"),
                report.get("vmStartupCleanupError"),
            )
        )
        assert expected_error.lower() in diagnostic.lower()
    assert report["responseFinished"] is True
    assert report["expectedResponse"] == "48213"
    assert report["taskPassed"] is True
    assert report["responseAsserted"] is (failure is None)
    if failure:
        assert report["failurePhase"] == (
            "cleanup" if failure == "missing_shutdown" else "vm_startup"
        )
    assert events.index("baseline-response") < events.index("startup-before-stop")
    assert events.index("stop-app") < events.index("verify-cleanup")
    assert result == (0 if failure is None else 1)
    if failure is None:
        phases = report["vmStartupPhases"]
        assert phases["startup-before-stop"]["startupState"] == "ready"
        assert phases["startup-before-stop-recheck"]["startupState"] == "ready"
        assert (
            events.index("startup-before-stop")
            < events.index("startup-before-stop-recheck")
            < events.index("stop-app")
        )
        timeline = report["vmStartupAfterCleanup"]["events"]
        names = [event["event"] for event in timeline]
        assert names.index("startup_complete") < names.index("shutdown_started")
        assert all(
            event["at"] != "2026-12-06 00:59:00"
            for event in phases["startup-before-stop"]["timeline"]["events"]
        )
    elif failure == "startup_failure":
        assert report["startupRecovery"]["lastResult"] == "startup_evidence_failure"
        assert "startup-before-stop-recheck" not in report["vmStartupPhases"]
    elif failure == "recheck_race":
        assert "startup failed" in report["vmStartupRecheckError"]
        assert report["vmStartupCleanupError"] == "VM startup failed before Desktop shutdown"
    else:
        assert report["vmStartupCleanupError"] == (
            "Full VM startup and intentional shutdown were not both recorded"
        )


@pytest.mark.skipif(os.name != "posix", reason="macOS probe uses POSIX signals")
@pytest.mark.parametrize(
    ("capability", "task_succeeds", "startup_succeeds", "toggles", "startup_retry"),
    [
        ("routing-on", True, True, True, False),
        ("routing-off", True, True, False, False),
        ("routing-on", False, True, False, False),
        ("routing-on", True, False, False, False),
        ("routing-off", True, False, False, False),
        ("skill", True, True, False, False),
        ("skill", False, True, False, False),
        ("routing-off", True, True, False, True),
    ],
)
def test_routing_capabilities_pass_native_preflight_before_measured_task(
    harness,
    tasks,
    monkeypatch,
    capability,
    task_succeeds,
    startup_succeeds,
    toggles,
    startup_retry,
):
    private = harness.root / "private"
    private.mkdir(mode=0o700)
    evidence = harness.probe.EVIDENCE / capability
    (harness.probe.EVIDENCE / "configuration.json").write_text('{"label":"model"}')
    profile = harness.root / harness.probe.DESKTOP_PROFILE
    profile.parent.mkdir(parents=True)
    profile.write_text('{"inferenceModels":[]}')
    vm_log = harness.root / harness.probe.VM_LOG
    vm_log.parent.mkdir(parents=True)
    vm_log.write_text("2026-12-06 01:00:00 [info] [VM:start] Startup complete\n")
    events = []

    class App:
        stopped = False

        def terminate(self):
            self.stopped = True
            events.append("stop-app")
            if capability == "skill":
                with vm_log.open("a") as output:
                    output.write("2026-12-06 01:02:00 [info] [VM:shutdown] App quit, stopping VM\n")

        def wait(self, **_kwargs):
            return 0

        def poll(self):
            return 0 if self.stopped else None

    app = App()

    def run_task(_desktop, _task, report, _deadline):
        events.append("task-submitted")
        report["submitted"] = True
        if not task_succeeds:
            raise RuntimeError("routing task failed")
        report["responseAsserted"] = True
        report["routingDisplayVerified"] = capability == "routing-on"
        with vm_log.open("a") as output:
            marker = (
                "[VM:start] Startup complete"
                if startup_succeeds
                else "Connection timeout after 60s"
            )
            output.write(f"2026-12-06 01:01:00 [info] {marker}\n")
        events.append("task-succeeded")

    wait_for_startup = harness.probe.wait_for_vm_startup

    def gate(*args, **kwargs):
        events.append("startup-gate")
        return wait_for_startup(*args, **kwargs)

    def run_toggles(*_args):
        events.append("toggles")

    def startup_probe(*_args):
        events.append("startup-probe")
        with vm_log.open("a") as output:
            output.write("2026-12-06 01:00:30 [info] [VM:start] Startup complete\n")

    monkeypatch.setattr(
        harness.probe,
        "process",
        SimpleNamespace(
            popen=lambda *_args, **_kwargs: app,
            run=lambda args, **_kwargs: subprocess.CompletedProcess(args, 0),
        ),
    )
    monkeypatch.setattr(
        harness.probe, "sys", SimpleNamespace(platform="darwin", modules=sys.modules)
    )
    monkeypatch.setitem(sys.modules, harness.probe.__name__, harness.probe)
    monkeypatch.setitem(sys.modules, "tasks", tasks)
    if capability == "skill":
        monkeypatch.setenv(harness.probe.ROUTING_BOOTSTRAP_ENV, "true")
    else:
        monkeypatch.delenv(harness.probe.ROUTING_BOOTSTRAP_ENV, raising=False)
    monkeypatch.setattr(harness.probe, "configured_model_label", lambda _profile: "model")
    monkeypatch.setattr(harness.probe, "select_model", lambda *_args: "model")
    monkeypatch.setattr(harness.probe, "wait_for_vm_startup", gate)
    monkeypatch.setattr(harness.probe, "ui", lambda *_args, **_kwargs: "[]")
    monkeypatch.setattr(
        tasks,
        "prepare_task",
        lambda *_args: {"capability": "skill" if capability == "skill" else "routing"},
    )
    monkeypatch.setattr(tasks, "new_task", lambda *_args: "[]")
    monkeypatch.setattr(tasks, "run_startup_probe", startup_probe)
    monkeypatch.setattr(tasks, "run_task", run_task)
    monkeypatch.setattr(tasks, "run_session_toggles", run_toggles)
    monkeypatch.setattr(tasks, "capture_sessions", lambda *_args: None)

    result = harness.probe.main(private, capability)

    report = json.loads((evidence / "result.json").read_text())
    assert events.count("task-submitted") == 1
    assert events.count("startup-gate") >= 1
    journey_succeeds = task_succeeds and (startup_succeeds or capability == "skill")
    assert ("toggles" in events) is (toggles and journey_succeeds)
    assert report["taskPassed"] is task_succeeds
    assert report["responseAsserted"] is journey_succeeds
    startup_phase = "startup-before-task" if capability == "skill" else "startup-after-routing-task"
    gate_positions = [index for index, event in enumerate(events) if event == "startup-gate"]
    task_position = events.index("task-submitted")
    assert gate_positions[0] < task_position
    if task_succeeds and journey_succeeds:
        assert result == 0
        assert report["vmStartupPhases"]["startup-before-task"]["startupState"] == "ready"
        assert report["vmStartupPhases"]["startup-before-task"]["passed"] is True
        if capability != "skill":
            assert report["vmStartupPhases"][startup_phase]["startupState"] == "ready"
            assert report["vmStartupPhases"][startup_phase]["passed"] is True
            assert events.index("task-succeeded") < gate_positions[-1]
        assert events.index("startup-probe") < events.index("task-submitted")
        if toggles:
            assert gate_positions[-1] < events.index("toggles")
    elif not task_succeeds:
        assert result == 1
        assert report["vmStartupPhases"]["startup-before-task"]["passed"] is True
        assert report["error"] == "routing task failed"
        assert report["failurePhase"] == "inference"
    elif capability != "skill":
        assert result == 1
        assert report["failurePhase"] == "vm_startup"
        assert report["vmStartupPhases"][startup_phase]["passed"] is False
        assert report["routingDisplayVerified"] is (capability == "routing-on")
        assert "timed out" in report["error"]


@pytest.mark.skipif(os.name != "posix", reason="macOS probe uses POSIX signals")
def test_shared_recovered_startup_uses_attempt_two_log_for_followup_phase(
    harness, tasks, monkeypatch
):
    private = harness.root / "private"
    private.mkdir(mode=0o700)
    first_attempt_log = private / "native.log"
    first_attempt_log.write_text("first attempt diagnostic output\n")
    recovered_log = private / "native-attempt-2.log"
    recovered_log.write_text("recovered skill phase\n")
    offset = recovered_log.stat().st_size
    (private / "native-offset.txt").write_text(str(offset))
    profile = harness.root / harness.probe.DESKTOP_PROFILE
    profile.parent.mkdir(parents=True)
    profile.write_text('{"inferenceModels":[]}')
    baseline = harness.probe.BASE_EVIDENCE
    (baseline / "configuration.json").write_text(
        json.dumps({"label": "model", "model": harness.probe.MODEL})
    )
    vm_log = harness.root / harness.probe.VM_LOG
    vm_log.parent.mkdir(parents=True)
    vm_log.write_text("")

    class App:
        def poll(self):
            return None

    app = App()
    shared_app = [app, {"logPath": str(recovered_log), "logOffset": offset}]
    task = {"capability": "routing", "routingEnabled": True}

    def run_task(_desktop, _task, report, _deadline):
        with recovered_log.open("a") as output:
            output.write("routing followup phase\n")
        report["responseAsserted"] = True
        report["routingDisplayVerified"] = True

    monkeypatch.setattr(Path, "home", classmethod(lambda cls: harness.root))
    monkeypatch.setattr(harness.probe.sys, "platform", "darwin")
    monkeypatch.setitem(sys.modules, harness.probe.__name__, harness.probe)
    monkeypatch.setitem(sys.modules, "tasks", tasks)
    monkeypatch.setattr(harness.probe, "configured_model_label", lambda _profile: "model")
    monkeypatch.setattr(harness.probe, "select_model", lambda *_args: "model")
    monkeypatch.setattr(harness.probe, "ui", lambda *_args, **_kwargs: "[]")
    monkeypatch.setattr(harness.probe, "wait_for_vm_startup", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(tasks, "new_task", lambda *_args: "[]")
    monkeypatch.setattr(
        harness.probe,
        "process",
        SimpleNamespace(run=lambda args, **_kwargs: subprocess.CompletedProcess(args, 0)),
    )
    monkeypatch.setattr(tasks, "run_task", run_task)
    monkeypatch.setattr(tasks, "run_session_toggles", lambda *_args: None)
    monkeypatch.setattr(tasks, "capture_sessions", lambda *_args: None)

    result = harness.probe.main(
        private,
        "routing-on",
        shared_app,
        vm_state={"ready": True},
        keep_app=True,
        prepared_task=task,
    )

    assert result == 0
    assert (baseline / "routing-on/native.log").read_text() == "routing followup phase\n"
    assert shared_app[1] == {
        "logPath": str(recovered_log),
        "logOffset": recovered_log.stat().st_size,
    }
    assert (private / "native-log-path.txt").read_text() == recovered_log.name
    assert int((private / "native-offset.txt").read_text()) == recovered_log.stat().st_size


@pytest.mark.skipif(os.name != "posix", reason="macOS probe uses POSIX signals")
@pytest.mark.parametrize("failure", [None, "skill", "routing-on", "vm_startup", "toggles"])
def test_skill_and_routing_share_one_owned_launch_without_replaying_tasks(
    harness, tasks, monkeypatch, failure
):
    private = harness.root / "private"
    private.mkdir(mode=0o700)
    evidence = harness.probe.EVIDENCE
    (evidence / "configuration.json").write_text(
        '{"label":"baseline-model","model":"system.ai.claude-haiku-4-5"}'
    )
    profile = harness.root / harness.probe.DESKTOP_PROFILE
    profile.parent.mkdir(parents=True)
    profile.write_text('{"inferenceModels":[]}')
    vm_log = harness.root / harness.probe.VM_LOG
    vm_log.parent.mkdir(parents=True)
    vm_log.write_text("")
    events = []

    class App:
        stopped = False

        def terminate(self):
            self.stopped = True
            events.append("stop")
            with vm_log.open("a") as output:
                output.write("2026-12-09 01:02:00 [info] [VM:shutdown] App quit, stopping VM\n")

        def wait(self, **_kwargs):
            return 0

        def poll(self):
            return 0 if self.stopped else None

    app = App()

    def prepare(capability, _desktop):
        events.append(f"prepare-{capability}")
        return {"capability": capability, "expectedModel": "system.ai.claude-sonnet-4-6"}

    def launch(*_args, **kwargs):
        assert events == ["prepare-routing-on", "prepare-skill"]
        events.append("launch")
        kwargs["stdout"].write("launch-only\n")
        return app

    def run_task(_desktop, task, report, _deadline):
        capability = task["capability"]
        if capability == "skill":
            assert task["expectedModel"] == "system.ai.claude-haiku-4-5"
            assert report["model"] == "system.ai.claude-haiku-4-5"
        else:
            assert report["model"] == harness.probe.MODEL
            assert task["expectedModel"] == "system.ai.claude-sonnet-4-6"
        events.append(capability)
        with (private / "native.log").open("a") as output:
            output.write(f"{capability}-only\n")
        if failure == capability:
            raise RuntimeError(f"{capability} failed")
        report["responseAsserted"] = True
        if capability == "skill":
            marker = "Startup failed" if failure == "vm_startup" else "Startup complete"
            with vm_log.open("a") as output:
                output.write(f"2026-12-09 01:01:00 [info] [VM:start] {marker}\n")

    def toggles(*_args):
        events.append("toggles")
        if failure == "toggles":
            raise RuntimeError("session controls failed")

    def startup_probe(*_args):
        events.append("startup-probe")
        with vm_log.open("a") as output:
            output.write("2026-12-09 01:00:30 [info] [VM:start] Startup complete\n")

    monkeypatch.setenv(harness.probe.ROUTING_BOOTSTRAP_ENV, "true")
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: harness.root))
    monkeypatch.setitem(sys.modules, "tasks", tasks)
    monkeypatch.setitem(sys.modules, harness.probe.__name__, harness.probe)
    monkeypatch.setattr(harness.probe.sys, "platform", "darwin")
    monkeypatch.setattr(harness.probe, "configured_model_label", lambda _profile: "model")
    selected_models = []
    monkeypatch.setattr(
        harness.probe,
        "select_model",
        lambda _snapshot, label: selected_models.append(label) or label,
    )
    monkeypatch.setattr(harness.probe, "ui", lambda *_args, **_kwargs: "[]")
    monkeypatch.setattr(
        harness.probe,
        "process",
        SimpleNamespace(popen=launch, run=lambda *_args, **_kwargs: None),
    )
    monkeypatch.setattr(tasks, "prepare_task", prepare)
    monkeypatch.setattr(tasks, "new_task", lambda *_args: "[]")
    monkeypatch.setattr(tasks, "run_startup_probe", startup_probe)
    monkeypatch.setattr(tasks, "run_task", run_task)
    monkeypatch.setattr(tasks, "run_session_toggles", toggles)
    monkeypatch.setattr(tasks, "capture_sessions", lambda *_args: None)

    assert harness.probe.run_skill_routing_task(private) == int(failure is not None)
    assert events.count("launch") == events.count("stop") == events.count("skill") == 1
    assert events.index("startup-probe") < events.index("skill")
    assert selected_models[0] == "baseline-model"
    if "routing-on" in events:
        assert selected_models[1] == "model"
    skill = json.loads((evidence / "skill/result.json").read_text())
    assert skill["passed"] is (failure not in {"skill", "vm_startup"})
    if failure in {"skill", "vm_startup"}:
        assert "routing-on" not in events
        assert not (evidence / "routing-on/result.json").exists()
        assert skill["failurePhase"] == ("inference" if failure == "skill" else "vm_startup")
        return
    assert events.count("routing-on") == 1
    assert events.index("skill") < events.index("routing-on") < events.index("stop")
    assert events.count("toggles") == (0 if failure == "routing-on" else 1)
    routing = json.loads((evidence / "routing-on/result.json").read_text())
    assert routing["passed"] is (failure is None)
    assert "routing-on-only" not in (evidence / "skill/native.log").read_text()
    assert "skill-only" not in (evidence / "routing-on/native.log").read_text()
    if failure is None:
        assert "exitCode" not in skill
        assert routing["exitCode"] == 0
        assert routing["vmStartupAfterCleanup"]["eventTypes"] == [
            "startup_complete",
            "shutdown_started",
        ]


@pytest.mark.parametrize("encoding", ["utf-8", "utf-8-sig"])
def test_activity_capture_tolerates_incomplete_native_transcripts(
    harness, tasks, monkeypatch, encoding
):
    label = "Read invoice · claude-haiku-5-5"
    transcript = harness.root / "native.jsonl"
    row = {"message": {"content": [{"name": "Agent", "input": {"description": label}}]}}
    transcript.write_text("\n" + json.dumps(row) + '\n{"partial":\n', encoding=encoding)
    snapshot = json.dumps([["AXButton", label, "", "", "", "1", "0"]])
    desktop = SimpleNamespace(
        EVIDENCE=harness.probe.EVIDENCE,
        save=harness.probe.save,
        ui=lambda *args, **kwargs: snapshot,
    )
    # Accessibility and screenshots require macOS; transcript parsing and artifact writes run here.
    monkeypatch.setattr(tasks, "process", SimpleNamespace(run=lambda *args, **kwargs: None))
    tasks.capture_routing_activity(desktop, {"transcript": str(transcript)})
    captured = json.loads((desktop.EVIDENCE / "agent-detail-0-ui.json").read_text())
    assert captured[0][1] == label


def test_failed_routing_task_retains_original_error_when_activity_capture_fails(
    harness, tasks, monkeypatch
):
    prompt = "Delegate the file read"
    transcript = tasks.session_root() / "org/account/projects/session/current.jsonl"
    transcript.parent.mkdir(parents=True)
    text = (
        "\n".join(
            json.dumps(row)
            for row in [
                {"message": {"role": "user", "content": prompt}},
                {
                    "message": {
                        "role": "assistant",
                        "model": "system.ai.claude-sonnet-4-6",
                        "stop_reason": "end_turn",
                        "content": "wrong",
                    }
                },
            ]
        )
        + "\n"
    )
    transcript.write_text(text)
    task = {
        "capability": "routing",
        "routingEnabled": True,
        "folder": "selected-folder",
        "prompt": prompt,
        "expected": "hidden-value",
        "parentModel": "system.ai.claude-sonnet-4-6",
        "candidates": ["system.ai.claude-sonnet-4-6"],
        "startedAfter": "2020-01-01T00:00:00+00:00",
        "routerLogDirectory": str(harness.root / "routing-logs"),
    }
    desktop = SimpleNamespace(
        ui=lambda *args, **kwargs: "[]",
        wait_for=lambda *args, **kwargs: "[]",
        save=harness.probe.save,
        record_wait=harness.probe.record_wait,
    )
    # Routing does not need a folder; run the real evidence and activity parsers.
    monkeypatch.setattr(
        tasks, "select_folder", lambda *args: pytest.fail("unexpected folder selection")
    )
    with pytest.raises(RuntimeError, match="No completed native delegation receipt"):
        tasks.run_task(desktop, task, {})
    assert (harness.probe.EVIDENCE / "session.jsonl").read_text() == text
    assert (
        "No native agent activity labels"
        in (harness.probe.EVIDENCE / "agent-activity-error.txt").read_text()
    )


@pytest.mark.parametrize(
    ("restart", "failures", "error", "status", "task_page", "recovers"),
    [
        ("during", (2,), "Claude window is unavailable", "passed", "Invoice - Claude", True),
        (
            "during",
            (2,),
            "Claude window is unavailable (AX error -25204)",
            "passed",
            "Invoice - Claude",
            True,
        ),
        ("during", (3,), "Claude process is unavailable", "passed", "Invoice - Claude", True),
        (
            "during",
            (2,),
            "Accessibility service is unavailable",
            "passed",
            "Invoice - Claude",
            False,
        ),
        ("none", (2,), "Accessibility service is unavailable", "passed", "Invoice - Claude", False),
        (
            "during",
            (2,),
            "Accessibility service is unavailable",
            "pending",
            "Invoice - Claude",
            False,
        ),
        ("during", (2,), "Accessibility service is unavailable", "passed", None, False),
        ("submit", (2,), "Claude window is unavailable", "passed", "Invoice - Claude", True),
        ("prior", (2,), "Claude window is unavailable", "passed", "Invoice - Claude", False),
        ("none", (2,), "Claude window is unavailable", "passed", "Invoice - Claude", False),
        ("none", (3,), "Claude process is unavailable", "passed", "Invoice - Claude", False),
        ("during", (2,), "Claude window is unavailable", "pending", "Invoice - Claude", False),
        ("during", (2,), "Accessibility permission denied", "passed", "Invoice - Claude", False),
        (
            "during",
            (2,),
            "AXPress failed for Show sidebar: -25204",
            "passed",
            "Invoice - Claude",
            False,
        ),
        (
            "during",
            (2,),
            "wrapped: Claude window is unavailable (AX error -25204) extra",
            "passed",
            "Invoice - Claude",
            False,
        ),
        (
            "none",
            (2,),
            "Claude window is unavailable (AX error -25204)",
            "passed",
            "Invoice - Claude",
            False,
        ),
        (
            "during",
            (2,),
            "Claude window is unavailable (AX error -25204)",
            "pending",
            "Invoice - Claude",
            False,
        ),
        ("during", (2,), "Claude window is unavailable", "passed", None, False),
        ("during", (2,), "Claude window is unavailable (AX error -25204)", "passed", None, False),
        ("during", (2, 3), "Claude window is unavailable", "passed", "Invoice - Claude", False),
    ],
)
def test_completed_followup_recovers_a_snapshot_only_after_vm_restart(
    harness, tasks, monkeypatch, restart, failures, error, status, task_page, recovers
):
    transcript = harness.root / "session.jsonl"
    transcript.write_text("{}\n")
    router = harness.root / "router"
    router.mkdir()
    (router / "cowork-session.jsonl").write_text("{}\n")
    page = "Invoice - Claude"
    snapshot = json.dumps([["AXWebArea", page, "", "", "", "1", "0"]])
    submitted = []
    snapshots = []
    display_checks = []
    restart_count = [0]

    def ui(operation, *args, **kwargs):
        assert operation == "snapshot"
        snapshots.append(operation)
        if len(snapshots) in failures:
            if restart == "during":
                restart_count[0] = 1
            raise RuntimeError(error)
        return snapshot

    desktop = SimpleNamespace(
        EVIDENCE=harness.probe.EVIDENCE,
        ui=ui,
        wait_for=lambda *args, **kwargs: snapshot,
        vm_restarts=lambda: restart_count[0],
        save=harness.probe.save,
    )
    task = {
        "capability": "routing",
        "routingEnabled": True,
        "followup": True,
        "taskPage": task_page,
        "prompt": "read once",
        "routerLogDirectory": str(router),
    }

    def type_followup(*args, **kwargs):
        if restart == "prior":
            restart_count[0] = 1

    def pointer_click(*args, **kwargs):
        submitted.append(args[2])
        if restart == "submit":
            restart_count[0] = 1

    monkeypatch.setattr(tasks, "type_followup", type_followup)
    monkeypatch.setattr(tasks, "pointer_click", pointer_click)
    monkeypatch.setattr(tasks, "runtime_task", lambda *args: object())
    monkeypatch.setattr(
        tasks, "inspect_sessions", lambda *args: {"status": status, "transcript": str(transcript)}
    )
    monkeypatch.setattr(tasks, "capture_routing_activity", lambda *args: None)
    monkeypatch.setattr(tasks, "assert_routing_display", lambda *args: display_checks.append(True))
    report = {}
    if recovers:
        tasks.run_task(desktop, task, report)
        assert report["passed"] and report["responseAsserted"]
        assert report["routingDisplayVerified"]
        assert display_checks == [True]
        assert (desktop.EVIDENCE / "routing-live-1-ui.json").read_text() == snapshot
    else:
        with pytest.raises(RuntimeError) as failure:
            tasks.run_task(desktop, task, report)
        assert str(failure.value) == error
        assert not report.get("passed", False)
    assert submitted == ["Send message"]


def test_task_timing_artifact_retains_correlated_failure_without_private_content(
    harness, tasks, monkeypatch
):
    monkeypatch.setenv("GITHUB_RUN_ID", "12345")
    monkeypatch.setenv("GITHUB_RUN_ATTEMPT", "2")
    monkeypatch.setenv("GITHUB_JOB", "cowork-inference-macos")
    monkeypatch.setenv("GITHUB_SHA", "a" * 40)
    monkeypatch.setenv("GITHUB_SERVER_URL", "https://github.com")
    monkeypatch.setenv("GITHUB_REPOSITORY", "databricks/unity-gateway")
    task = {
        "capability": "routing",
        "followup": True,
        "taskPage": "private page",
        "prompt": "private prompt test-bearer",
        "sessionId": "12345678-1234-1234-1234-123456789abc",
    }
    desktop = SimpleNamespace(EVIDENCE=harness.probe.EVIDENCE)
    (desktop.EVIDENCE / "version.txt").write_text("4.23118.0\n")
    monkeypatch.setattr(tasks, "type_followup", lambda *args, **kwargs: None)
    desktop.ui = lambda *args, **kwargs: (_ for _ in ()).throw(RuntimeError("private UI failure"))
    desktop.save = harness.probe.save
    with pytest.raises(RuntimeError, match="private UI failure"):
        tasks.run_task(desktop, task, {})
    text = (desktop.EVIDENCE / "phase-timing.jsonl").read_text()
    events = [json.loads(line) for line in text.splitlines()]
    assert [event["boundary"] for event in events] == ["start", "error"]
    assert all(event["session_id"] == "12345678-1234-1234-1234-123456789abc" for event in events)
    assert all(event["run_id"] == "12345" and event["run_attempt"] == "2" for event in events)
    assert all(event["job"] == "cowork-inference-macos" for event in events)
    assert all(event["commit"] == "a" * 40 for event in events)
    assert all(
        event["run_url"]
        == "https://github.com/databricks/unity-gateway/actions/runs/12345/attempts/2"
        for event in events
    )
    assert all(event["job_url"] is None for event in events)
    assert all(event["desktop_version"] == "4.23118.0" for event in events)
    assert all(
        event["python_version"] == ".".join(map(str, sys.version_info[:3])) for event in events
    )
    assert all(
        event[key] is None for event in events for key in ("child_id", "request_id", "trace_id")
    )
    assert "private" not in text and "test-bearer" not in text


@pytest.mark.parametrize(
    ("capture_mode", "initial_session"),
    [("ok", False), ("ok", True), ("io-error", False), ("io-timeout", False), ("alarm", False)],
)
def test_task_timing_does_not_change_success(
    harness, tasks, monkeypatch, capture_mode, initial_session
):
    session_id = "12345678-1234-1234-1234-123456789abc"
    transcript = harness.root / f"{session_id}.jsonl"
    transcript.write_text("{}\n")
    task = {
        "capability": "routing",
        "routingEnabled": False,
        "followup": True,
        "taskPage": "existing page",
        "prompt": "private prompt",
    }
    if initial_session:
        task["sessionId"] = session_id
    desktop = SimpleNamespace(
        EVIDENCE=harness.probe.EVIDENCE,
        ui=lambda *args, **kwargs: "[]",
        save=harness.probe.save,
    )
    monkeypatch.setattr(tasks, "type_followup", lambda *args, **kwargs: None)
    monkeypatch.setattr(tasks, "pointer_click", lambda *args, **kwargs: None)
    monkeypatch.setattr(tasks, "runtime_task", lambda *args: object())
    monkeypatch.setattr(
        tasks, "inspect_sessions", lambda *args: {"status": "passed", "transcript": str(transcript)}
    )
    artifact = desktop.EVIDENCE / "phase-timing.jsonl"
    if capture_mode == "io-error":
        artifact.mkdir()
    elif capture_mode in {"alarm", "io-timeout"}:
        original_open = Path.open

        class BoundaryWriter:
            def __init__(self, stream):
                self.stream = stream

            def __enter__(self):
                self.stream.__enter__()
                return self

            def __exit__(self, *args):
                return self.stream.__exit__(*args)

            def write(self, text):
                if json.loads(text)["boundary"] == "finish":
                    if capture_mode == "alarm":
                        raise tasks.ProbeStopped("SIGALRM")
                    raise TimeoutError("artifact I/O timeout")
                return self.stream.write(text)

        def open_with_alarm(path, *args, **kwargs):
            stream = original_open(path, *args, **kwargs)
            return BoundaryWriter(stream) if path == artifact else stream

        monkeypatch.setattr(Path, "open", open_with_alarm)
    report = {}
    if capture_mode == "alarm":
        with pytest.raises(TimeoutError, match="SIGALRM"):
            tasks.run_task(desktop, task, report)
    else:
        tasks.run_task(desktop, task, report)
    assert report["passed"] and report["responseAsserted"]
    if capture_mode == "ok":
        events = [json.loads(line) for line in artifact.read_text().splitlines()]
        assert [event["boundary"] for event in events] == [
            "start",
            "submitted",
            "observed",
            "finish",
        ]
        assert [event["session_id"] for event in events] == [
            session_id if initial_session else None,
            session_id if initial_session else None,
            session_id,
            session_id,
        ]
        assert "private prompt" not in artifact.read_text()


@pytest.mark.parametrize("alarm", [False, True])
def test_timing_version_read_distinguishes_io_timeout_from_probe_alarm(
    harness, tasks, monkeypatch, alarm
):
    original_open = Path.open

    def open_with_alarm(path, *args, **kwargs):
        if path.name == "version.txt":
            if alarm:
                raise tasks.ProbeStopped("SIGALRM")
            raise TimeoutError("artifact I/O timeout")
        return original_open(path, *args, **kwargs)

    monkeypatch.setattr(Path, "open", open_with_alarm)
    if alarm:
        with pytest.raises(TimeoutError, match="SIGALRM"):
            with tasks.phase_timing(harness.probe, "task"):
                pass
    else:
        with tasks.phase_timing(harness.probe, "task"):
            pass
        events = [
            json.loads(line)
            for line in (harness.probe.EVIDENCE / "phase-timing.jsonl").read_text().splitlines()
        ]
        assert all(event["desktop_version"] is None for event in events)


def test_timing_samples_boundaries_before_metadata_io(harness, tasks, monkeypatch):
    now = [0.0]
    reads = []
    monkeypatch.setattr(tasks, "time", SimpleNamespace(monotonic=lambda: now[0]))
    original_open = Path.open

    class SlowVersion(io.StringIO):
        def read(self, size=-1):
            reads.append(size)
            now[0] += 7
            return super().read(size)

    def open_slow_version(path, *args, **kwargs):
        if path.name == "version.txt":
            return SlowVersion("4.23118.0")
        return original_open(path, *args, **kwargs)

    monkeypatch.setattr(Path, "open", open_slow_version)
    with tasks.phase_timing(harness.probe, "task"):
        pass
    events = [
        json.loads(line)
        for line in (harness.probe.EVIDENCE / "phase-timing.jsonl").read_text().splitlines()
    ]
    assert [event["elapsed_seconds"] for event in events] == [0, 7]
    assert reads == [129]
    assert all(event["desktop_version"] == "4.23118.0" for event in events)


@pytest.mark.parametrize(
    ("action", "name", "phase"),
    [("off", "command", "off"), ("logs --id private-id", "logs-detail", "logs-detail")],
)
def test_session_command_timing_is_correlated_without_recording_arguments(
    harness, tasks, monkeypatch, action, name, phase
):
    session_id = "12345678-1234-1234-1234-123456789abc"
    transcript = harness.root / f"{session_id}.jsonl"
    transcript.write_text("")
    now = [0.0]
    monkeypatch.setattr(tasks, "time", SimpleNamespace(monotonic=lambda: now[0]))
    calls = iter([[], [{"message": {}}]])

    def read_records(path):
        rows = next(calls)
        if rows:
            now[0] += 2
        return rows

    monkeypatch.setitem(tasks.session_evidence, "read_records", read_records)
    monkeypatch.setitem(tasks.session_evidence, "command_output", lambda *args: "complete")

    def followup(*args, record, **kwargs):
        record("navigation-start")

    monkeypatch.setattr(tasks, "type_followup", followup)

    def send(*args, **kwargs):
        now[0] += 5

    def snapshot(*args, **kwargs):
        now[0] += 3
        return json.dumps([["AXStaticText", "complete", "", "", ""]])

    monkeypatch.setattr(tasks, "pointer_click", send)
    desktop = SimpleNamespace(
        EVIDENCE=harness.probe.EVIDENCE,
        ui=snapshot,
        save=harness.probe.save,
    )
    tasks.run_session_command(desktop, transcript, action, ["complete"], name, task_page="page")
    text = (desktop.EVIDENCE / "phase-timing.jsonl").read_text()
    events = [json.loads(line) for line in text.splitlines()]
    assert [event["boundary"] for event in events] == [
        "start",
        "navigation-start",
        "snapshot-start",
        "snapshot-finish",
        "send-start",
        "submitted",
        "observed",
        "finish",
    ]
    assert all(event["phase"] == phase and event["session_id"] == session_id for event in events)
    elapsed = {event["boundary"]: event["elapsed_seconds"] for event in events}
    for start, end, minimum in [
        ("snapshot-start", "snapshot-finish", 3),
        ("send-start", "submitted", 5),
        ("submitted", "observed", 2),
        ("observed", "finish", 3),
    ]:
        assert elapsed[end] - elapsed[start] >= minimum
    assert "private-id" not in text


@pytest.mark.parametrize("native_format", ["system", "assistant"])
@pytest.mark.parametrize("defect", [None, "wrong-model", "inference"])
@pytest.mark.parametrize(
    ("model", "escaped"),
    [
        (
            "anthropic-aigw-115121115116101109.097105.103112116045054045049045115111108[1m]",
            "anthropic-aigw-115121115116101109.097105.103112116045054045049045115111108&#91;1m&#93;",
        ),
        ("team.models.my_model", "team.models.my&#95;model"),
        ("model&variant", "model&amp;variant"),
    ],
)
def test_session_command_checks_rendered_markdown_without_accepting_wrong_output(
    harness, tasks, monkeypatch, native_format, defect, model, escaped
):
    transcript = harness.root / "session.jsonl"
    transcript.write_text("")
    action = "logs --id abcd1234"
    selected = "different-model" if defect == "wrong-model" else escaped
    output = f"### Routing decision abcd1234\n\n| Selected | {selected} |"
    command = {"commandRun": {"command": "ug:smart-router", "args": action}}
    if native_format == "system":
        command.update(
            type="system",
            subtype="local_command",
            content=f"<local-command-stdout>{output}</local-command-stdout>",
        )
    else:
        command.update(type="assistant", message={"model": "<synthetic>", "content": output})
    records = [command]
    if defect == "inference":
        records.append({"type": "assistant", "message": {"model": "real-model"}})

    # Native input is unavailable here; keep transcript parsing and both output checks real.
    monkeypatch.setattr(tasks, "type_followup", lambda *args, **kwargs: None)
    monkeypatch.setattr(
        tasks,
        "pointer_click",
        lambda *args: transcript.write_text("\n".join(map(json.dumps, records)) + "\n"),
    )
    desktop = SimpleNamespace(
        ui=lambda *args: json.dumps(
            [["AXStaticText", f"Routing decision abcd1234 {model}", "", "", ""]]
        ),
        save=harness.probe.save,
    )
    expected = ["Routing decision abcd1234", model]
    if defect:
        error = (
            "did not complete locally"
            if defect == "wrong-model"
            else "unexpectedly invoked inference"
        )
        with pytest.raises(RuntimeError, match=error):
            tasks.run_session_command(desktop, transcript, action, expected, task_page="page")
    else:
        tasks.run_session_command(desktop, transcript, action, expected, task_page="page")


@pytest.mark.parametrize(("kind", "delay"), [("task", 301), ("command", 61)])
def test_timing_write_does_not_extend_default_deadlines(harness, tasks, monkeypatch, kind, delay):
    from contextlib import contextmanager

    now = [0.0]
    monkeypatch.setattr(
        tasks, "time", SimpleNamespace(monotonic=lambda: now[0], sleep=lambda _: None)
    )

    @contextmanager
    def slow_timing(*args, **kwargs):
        def record(boundary, *args):
            if boundary == "submitted":
                now[0] += delay

        yield record

    monkeypatch.setattr(tasks, "phase_timing", slow_timing)
    monkeypatch.setattr(tasks, "select_folder", lambda *args: None)
    monkeypatch.setattr(tasks, "type_followup", lambda *args, **kwargs: None)
    monkeypatch.setattr(tasks, "pointer_click", lambda *args, **kwargs: None)
    monkeypatch.setitem(tasks.session_evidence, "read_records", lambda path: [])
    desktop = SimpleNamespace(
        EVIDENCE=harness.probe.EVIDENCE,
        wait_for=lambda *args, **kwargs: None,
        ui=lambda *args, **kwargs: "[]",
        save=lambda *args: None,
        record_wait=lambda *args: None,
    )
    if kind == "task":
        with pytest.raises(RuntimeError, match="No completed native task"):
            tasks.run_task(desktop, {"capability": "file", "prompt": "probe"}, {})
    else:
        with pytest.raises(RuntimeError, match="did not complete locally"):
            tasks.run_session_command(
                desktop, harness.root / "session.jsonl", "off", [], task_page="page"
            )
    assert now[0] == delay


def test_timing_artifact_rejects_untrusted_identifiers(harness, tasks, monkeypatch):
    for key in (
        "GITHUB_RUN_ID",
        "GITHUB_RUN_ATTEMPT",
        "GITHUB_JOB",
        "GITHUB_SHA",
        "GITHUB_SERVER_URL",
        "GITHUB_REPOSITORY",
    ):
        monkeypatch.setenv(key, "private-secret")
    with tasks.phase_timing(harness.probe, "task", "private-secret", "private-secret"):
        pass
    text = (harness.probe.EVIDENCE / "phase-timing.jsonl").read_text()
    assert "private-secret" not in text
    for line in text.splitlines():
        event = json.loads(line)
        assert all(
            event[key] is None
            for key in (
                "capability",
                "session_id",
                "run_id",
                "run_attempt",
                "job",
                "commit",
                "run_url",
                "job_url",
            )
        )


def test_timing_artifact_bounds_metadata(harness, tasks, monkeypatch):
    monkeypatch.setenv("GITHUB_RUN_ID", "123")
    monkeypatch.setenv("GITHUB_SERVER_URL", "https://" + "a" * 254)
    monkeypatch.setenv("GITHUB_REPOSITORY", "a/b")
    (harness.probe.EVIDENCE / "version.txt").write_text("1" * 500)
    with tasks.phase_timing(harness.probe, "task"):
        pass
    events = [
        json.loads(line)
        for line in (harness.probe.EVIDENCE / "phase-timing.jsonl").read_text().splitlines()
    ]
    assert all(event["run_url"] is None and event["desktop_version"] is None for event in events)


@pytest.mark.parametrize("capability", ["file", "routing"])
def test_pending_native_task_retains_elapsed_state_without_extending_deadline(
    harness, tasks, monkeypatch, capsys, capability
):
    now = 0

    def advance(seconds):
        nonlocal now
        now += seconds

    clock = SimpleNamespace(monotonic=lambda: now, sleep=advance)
    monkeypatch.setattr(tasks, "time", clock)
    monkeypatch.setattr(harness.probe, "time", clock)
    monkeypatch.setattr(tasks, "select_folder", lambda *_: None)
    task = {
        "capability": capability,
        "routingEnabled": True,
        "routerLogDirectory": str(harness.root / "routing-logs"),
        "prompt": "read the hidden file test-bearer",
        "startedAfter": "2020-01-01T00:00:00+00:00",
    }
    transcript = tasks.session_root() / "org/account/projects/session/current.jsonl"
    transcript.parent.mkdir(parents=True)
    transcript.write_text(json.dumps({"message": {"role": "user", "content": task["prompt"]}}))
    desktop = SimpleNamespace(
        ui=lambda *args, **kwargs: json.dumps(
            [["AXWebArea", "Invoice - Claude", "", "", "", "1", "0"]]
        ),
        wait_for=lambda *args, **kwargs: "[]",
        save=harness.probe.save,
        record_wait=harness.probe.record_wait,
    )
    report = {}
    with pytest.raises(RuntimeError, match="successful tool evidence after"):
        tasks.run_task(desktop, task, report, deadline=3)
    assert now == 3 and report["submitted"]
    if capability == "routing":
        assert report["taskPage"] == "Invoice - Claude"
        assert (harness.probe.EVIDENCE / "task-page-ui.json").exists()
    assert report["session"]["status"] == "pending"
    assert report["session"]["transcript"] == str(transcript)
    state = json.loads((harness.probe.EVIDENCE / "wait-state.json").read_text())
    assert state["elapsedSeconds"] == 3
    assert state["lastObservation"]["transcript"] == str(transcript)
    assert "Cowork wait:" in capsys.readouterr().out


@pytest.mark.parametrize("snapshot", ["not-json", '[[] , ["AXWebArea"]]'])
@pytest.mark.parametrize("retained", [False, True])
def test_task_page_capture_ignores_invalid_snapshot(
    harness, tasks, monkeypatch, snapshot, retained
):
    # Malformed native Accessibility output must not erase a previously observed task.
    monkeypatch.setattr(
        harness.probe,
        "process",
        SimpleNamespace(
            run=lambda *args, **kwargs: subprocess.CompletedProcess(args, 0, stdout=snapshot)
        ),
    )
    report = {"taskPage": "Invoice - Claude"} if retained else {}
    tasks.capture_task_page(harness.probe, report, snapshot=snapshot if retained else None)
    assert report.get("taskPage") == ("Invoice - Claude" if retained else None)
    if snapshot == "not-json":
        assert report["taskPageCaptureError"]


@pytest.mark.parametrize(
    "initial_page, final_page",
    [
        ("New task - Claude", "Invoice - Claude"),
        ("Invoice - Claude", "New task - Claude"),
        ("Provisional task - Claude", "Invoice - Claude"),
    ],
)
def test_successful_routing_task_retains_page_from_initial_or_final_snapshot(
    harness, tasks, monkeypatch, initial_page, final_page
):
    pages = iter([initial_page, final_page])

    def ui(operation, *args, **kwargs):
        if operation == "snapshot":
            return json.dumps([["AXWebArea", next(pages), "", "", "", "1", "0"]])
        return ""

    transcript = harness.root / "native.jsonl"
    transcript.write_text("{}")
    task = {
        "capability": "routing",
        "routingEnabled": True,
        "routerLogDirectory": str(harness.root / "routing-logs"),
        "prompt": "Read invoice",
    }
    desktop = SimpleNamespace(ui=ui, wait_for=lambda *args, **kwargs: "[]", save=harness.probe.save)
    # Native completion/model-display validation is covered independently; run real task orchestration.
    monkeypatch.setattr(tasks, "select_folder", lambda *args: None)
    monkeypatch.setattr(
        tasks, "inspect_sessions", lambda *args: {"status": "passed", "transcript": str(transcript)}
    )
    monkeypatch.setattr(tasks, "capture_routing_activity", lambda *args: None)
    monkeypatch.setattr(tasks, "assert_routing_display", lambda *args: None)
    report = {}
    tasks.run_task(desktop, task, report)
    assert report["passed"] and report["taskPage"] == "Invoice - Claude"
    assert json.loads((harness.probe.EVIDENCE / "response-ui.json").read_text())[0][1] == final_page
    assert (
        json.loads((harness.probe.EVIDENCE / "task-page-ui.json").read_text())[0][1]
        == "Invoice - Claude"
    )


@pytest.mark.parametrize(
    "pages",
    [
        ["Invoice - Claude"],
        ["New task - Claude", "Invoice - Claude"],
        ["Invoice - Claude", "Other - Claude"],
        ["New task - Claude"],
    ],
)
def test_toggle_command_failure_keeps_phase_evidence(harness, tasks, monkeypatch, pages):
    def unavailable(*args, **kwargs):
        raise RuntimeError("Claude process is unavailable test-bearer")

    monkeypatch.setattr(tasks, "run_session_command", unavailable)
    original = harness.probe.EVIDENCE
    report = {"session": {"transcript": str(harness.root / "parent.jsonl")}}
    monkeypatch.setattr(
        harness.probe,
        "ui",
        lambda *args: json.dumps([["AXWebArea", page, "", "", "", "1", "0"] for page in pages]),
    )
    tasks.capture_task_page(harness.probe, report)
    (original / "response-ui.json").write_text(json.dumps([["AXWebArea", "New task - Claude"]]))
    ambiguous = len([p for p in pages if p != "New task - Claude"]) != 1
    with pytest.raises(
        RuntimeError, match="Could not identify" if ambiguous else "Claude process is unavailable"
    ):
        tasks.run_session_toggles(harness.probe, {"routerLogDirectory": str(harness.root)}, report)
    assert harness.probe.EVIDENCE == original
    if ambiguous:
        assert report["togglePhases"] == []
        return
    phase = json.loads((original / "session-off/result.json").read_text())
    assert not phase["passed"] and not phase["nativeCommandVerified"]
    assert phase["error"] == "Claude process is unavailable [REDACTED]"


def test_wait_diagnostics_keep_clean_embedded_json_unchanged(harness):
    clean = '[["AXTextArea","Write your prompt to Claude"]]'
    assert harness.probe.redact_json_value({"ui": clean, "count": "3"}) == {
        "ui": clean,
        "count": "3",
    }


def test_wait_diagnostics_redact_ui_and_console(harness, capsys):
    snapshot = json.dumps(
        [["AXTextArea", "Authorization: Bearer\nfake-value", "Bearer quoted-value", "test-bearer"]]
    )
    harness.probe.record_wait("prompt editor", 0, snapshot)
    state = (harness.probe.EVIDENCE / "wait-state.json").read_text()
    console = capsys.readouterr().out
    for value in ("fake-value", "quoted-value", "test-bearer"):
        assert value not in state + console
    observation = json.loads(json.loads(state)["lastObservation"])
    assert observation[0][1:] == [
        "Authorization: Bearer [REDACTED]",
        "Bearer [REDACTED]",
        "[REDACTED]",
    ]
    assert json.loads(console.removeprefix("Cowork wait: "))["lastObservation"]
    harness.probe.save("last-ui.json", snapshot)
    saved_snapshot = (harness.probe.EVIDENCE / "last-ui.json").read_text()
    assert json.loads(saved_snapshot) == observation
    assert "fake-value" not in saved_snapshot and "quoted-value" not in saved_snapshot


@pytest.mark.parametrize("native_format", ["system", "assistant"])
@pytest.mark.parametrize(
    ("display_model", "selected_model", "rendered_model", "passes"),
    [
        ("GLM 5.3 Flash", "encoded", "GLM 5.3 Flash", True),
        ("GLM 5.3 Flash", "encoded", "", False),
        ("GLM 5.3 Flash", "encoded", "GLM 5.2", False),
        (None, "encoded", "glm-5-3-flash", True),
        (None, "system.ai.claude-haiku-5-5", "claude-haiku-5-5", True),
    ],
)
def test_toggle_logs_validate_readable_model_labels(
    harness,
    tasks,
    monkeypatch,
    native_format,
    display_model,
    selected_model,
    rendered_model,
    passes,
):
    if selected_model == "encoded":
        selected_model = (
            "anthropic-aigw-115121115116101109.097105.103108109045053045051045102108097115104"
        )
    decision = {"decision_id": "abcd1234", "selected_model": selected_model}
    if display_model is not None:
        decision["display_model"] = display_model
    transcript = harness.root / "parent.jsonl"
    transcript.write_text(json.dumps({"uuid": "checkpoint"}) + "\n")
    current_command = []
    output = [""]

    def type_followup(desktop, prompt, **kwargs):
        current_command[:] = [prompt.removeprefix("/smart-router ")]

    def submit(*args):
        action = current_command[0]
        if action in {"off", "on"}:
            output[0] = f"Smart Router is {action}"
        elif action == "logs":
            output[0] = "1 routed subagents this session abcd1234"
        else:
            assert action == "logs --id abcd1234"
            output[0] = f"### Routing decision abcd1234\n\n| Selected | {rendered_model} |"
        command = {"commandRun": {"command": "ug:smart-router", "args": action}}
        if native_format == "system":
            command.update(
                type="system",
                subtype="local_command",
                content=f"<local-command-stdout>{output[0]}</local-command-stdout>",
            )
        else:
            command.update(type="assistant", message={"model": "<synthetic>", "content": output[0]})
        with transcript.open("a") as stream:
            stream.write(json.dumps(command) + "\n")

    # Native UI and follow-up inference are unavailable; keep command parsing and validation real.
    monkeypatch.setattr(tasks, "type_followup", type_followup)
    monkeypatch.setattr(tasks, "pointer_click", submit)
    monkeypatch.setattr(tasks, "run_task", lambda desktop, task, report: report.update(passed=True))
    monkeypatch.setattr(tasks, "capture_sessions", lambda *args: None)
    desktop = SimpleNamespace(
        EVIDENCE=harness.probe.EVIDENCE,
        save=harness.probe.save,
        ui=lambda *args: json.dumps([["AXStaticText", output[0], "", "", ""]]),
    )
    report = {
        "taskPage": "Greeting - Claude",
        "session": {"transcript": str(transcript), "routingDecisions": [decision]},
    }
    task = {"routerLogDirectory": str(harness.root), "prompt": "Ask a child to greet"}
    if not passes:
        with pytest.raises(RuntimeError, match="did not complete locally"):
            tasks.run_session_toggles(desktop, task, report)
        assert not report["togglePhases"][0]["passed"]
        assert "logsDisplayVerified" not in report["togglePhases"][0]
        return
    tasks.run_session_toggles(desktop, task, report)
    assert [phase["action"] for phase in report["togglePhases"]] == ["off", "on"]
    assert all(
        phase["passed"] and phase["nativeCommandVerified"] and phase["logsDisplayVerified"]
        for phase in report["togglePhases"]
    )


def test_unreadable_desktop_log_does_not_fail_successful_toggles(harness, tasks, monkeypatch):
    (harness.probe.EVIDENCE / "response-ui.json").write_text(
        json.dumps([["AXWebArea", "Invoice - Claude"]])
    )
    logs = harness.root / "Library/Logs/Claude-3p"
    logs.mkdir(parents=True)
    unreadable = logs / "a.log"
    unreadable.write_text("unreadable")
    (logs / "b.log").write_text("available")
    read_bytes = Path.read_bytes

    def read_log(path):
        if path == unreadable:
            raise PermissionError("unreadable log")
        return read_bytes(path)

    monkeypatch.setattr(Path, "read_bytes", read_log)
    monkeypatch.setattr(tasks, "run_session_command", lambda *args, **kwargs: None)
    followups = []

    def run_task(desktop, task, report):
        followups.append(task)
        report.update(passed=True)

    monkeypatch.setattr(tasks, "run_task", run_task)
    transcript = harness.root / "parent.jsonl"
    transcript.write_text(json.dumps({"uuid": "checkpoint"}) + "\n")
    task = {
        "capability": "routing",
        "startedAfter": "2020-01-01T00:00:00+00:00",
        "prompt": "Ask a child to say hello",
        "routerLogDirectory": str(harness.root),
    }
    report = {
        "taskPage": "Invoice - Claude",
        "session": {
            "transcript": str(transcript),
            "routingDecisions": [{"decision_id": "abcdefgh", "selected_model": "system.ai.model"}],
        },
    }
    tasks.run_session_toggles(harness.probe, task, report)
    assert all(phase["passed"] for phase in report["togglePhases"])
    assert [phase["routingEnabled"] for phase in followups] == [False, True]
    assert all(not {"expected", "expectedFile", "folder"} & phase.keys() for phase in followups)
    assert (
        harness.probe.EVIDENCE / "session-off/desktop-log-Library-Logs-Claude-3p-b.log"
    ).read_text() == "available"


def test_routing_capture_retains_matching_parent_child_and_decision(harness, tasks):
    parent = tasks.session_root() / "org/account/projects/session/current.jsonl"
    child = parent.parent / "current/subagents/agent-child.jsonl"
    unrelated = parent.parent / "other/subagents/agent-other.jsonl"
    history = harness.root / ".ucode/smart-router/sessions/cowork-current.jsonl"
    for path, text in (
        (parent, '"Delegate the file read"\n'),
        (child, '{"agentId":"child"}\n'),
        (history, '{"type":"decision"}\n'),
        (unrelated, '"unrelated"\n'),
    ):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)
    task = {
        "capability": "routing",
        "prompt": "Delegate the file read",
        "startedAfter": "2020-01-01T00:00:00+00:00",
        "routerLogDirectory": str(history.parent),
    }
    tasks.capture_sessions(harness.probe, task)
    files = list(harness.probe.EVIDENCE.iterdir())
    timing = harness.probe.EVIDENCE / "phase-timing.jsonl"
    events = [json.loads(line) for line in timing.read_text().splitlines()]
    assert [event["boundary"] for event in events] == ["start", "finish"]
    assert all(event["phase"] == "capture" for event in events)
    assert {path.read_text() for path in files if path != timing} == {
        parent.read_text(),
        child.read_text(),
        history.read_text(),
    }


@pytest.mark.parametrize(
    "recent, click_error",
    [(None, False), ("other", False), ("matching", False), ("matching", True)],
)
def test_folder_selection_handles_recent_menu_before_native_picker(
    harness, tasks, monkeypatch, recent, click_error
):
    labels = ["Project or folder"]
    folder = str(harness.root / "Documents/CoworkProbe")

    def snapshot():
        return json.dumps([["AXStaticText", label, "", "", "", "1", "0"] for label in labels])

    def wait_for(expected, **kwargs):
        assert matches_labels(snapshot(), expected, **kwargs)
        return snapshot()

    def ui(operation, label=None):
        if operation == "snapshot":
            return snapshot()
        if operation == "pid":
            return "123"
        assert operation == "click" and label in labels
        menu = ["Add folder", folder if recent == "matching" else "/Users/runner/Other"]
        labels[:] = {
            "Project or folder": menu if recent else ["Add folders to this session"],
            "Select Folder": ["Allow Claude to access “CoworkProbe”?", "Allow"],
            "Allow": ["CoworkProbe selected"],
        }[label]

    # Native pointer/keyboard input is external; folder-selection control flow stays real.
    def native_input(args, **kwargs):
        if Path(args[0]).name == "desktop-pointer":
            target = folder if recent == "matching" else "Add folder"
            assert args[1:] == ["click", "123", "AXStaticText", target, "15"]
            if click_error:
                return subprocess.CompletedProcess(args, 1, stdout="", stderr="Click failed")
            labels[:] = (
                ["Allow Claude to access “CoworkProbe”?", "Allow"]
                if recent == "matching"
                else ["Add folders to this session"]
            )
        else:
            assert args[0] == "/usr/bin/osascript"
            action, value = args[-2:]
            if action == "go-to-folder":
                labels[:] = ["Go to the folder:"]
            elif action == "path":
                assert value == folder
                labels[:] = [folder, "Go to:"]
            elif action == "return":
                labels[:] = ["Select Folder"]
            else:
                pytest.fail(f"Unexpected native keyboard action: {action}")
        return subprocess.CompletedProcess(args, 0, stdout="", stderr="")

    monkeypatch.setattr(tasks, "process", SimpleNamespace(run=native_input))
    desktop = SimpleNamespace(TEMP=harness.root, ui=ui, wait_for=wait_for, save=harness.probe.save)
    if click_error:
        with pytest.raises(RuntimeError, match="click failed"):
            tasks.select_folder(desktop, {"folder": folder})
        assert not (harness.probe.EVIDENCE / "folder-selected.json").exists()
        return
    tasks.select_folder(desktop, {"folder": folder})
    assert matches_labels(
        (harness.probe.EVIDENCE / "folder-selected.json").read_text(), "CoworkProbe selected"
    )


def test_mcp_task_restricts_native_search_only_while_desktop_runs(harness, tasks, monkeypatch):
    private = harness.root / "private"
    private.mkdir(mode=0o700)
    evidence = harness.probe.EVIDENCE
    (evidence / "configuration.json").write_text(json.dumps({"label": harness.probe.MODEL}))
    profile = (
        harness.root / "Library/Application Support/Claude-3p/configLibrary/"
        "5b36a0b9-b56d-47cf-b6a4-0904e0bc14f6.json"
    )
    profile.parent.mkdir(parents=True)
    original = b'{"disabledBuiltinTools":["Read(secret/**)"],"managedMcpServers":[{"name":"web_search","args":["mcp-proxy"]}]}\n'
    profile.write_bytes(original)
    observed = []

    def prepare(*_):
        connector = json.loads(profile.read_text())["managedMcpServers"][0]
        assert connector["env"]["UCODE_RELAYED_PROXY_DIAGNOSTICS"] == "1"
        return {"capability": "mcp"}

    monkeypatch.setattr(tasks, "prepare_task", prepare)
    monkeypatch.setattr(tasks, "capture_sessions", lambda *_: None)

    def native_run(args, **kwargs):
        if len(args) > 1 and str(args[1]).endswith("desktop-policy.py"):
            return subprocess.run(args, **kwargs)
        if args[0] == "/usr/bin/pkill":
            return subprocess.CompletedProcess(args, 0)
        if args[0] == "/usr/bin/pgrep":
            return subprocess.CompletedProcess(args, 1)
        raise OSError("Accessibility unavailable")

    def launch_native(*args, **kwargs):
        observed.append(json.loads(profile.read_text())["disabledBuiltinTools"])
        return SimpleNamespace(
            terminate=lambda: observed.append(
                json.loads(profile.read_text())["disabledBuiltinTools"]
            ),
            wait=lambda **kwargs: 0,
            poll=lambda: 0,
        )

    monkeypatch.setattr(
        harness.probe, "process", SimpleNamespace(run=native_run, popen=launch_native)
    )
    monkeypatch.setitem(sys.modules, "tasks", tasks)
    monkeypatch.setitem(sys.modules, harness.probe.__name__, harness.probe)
    monkeypatch.setattr(
        harness.probe,
        "sys",
        SimpleNamespace(platform="darwin", modules=sys.modules, executable=sys.executable),
    )
    if os.name == "nt":
        monkeypatch.setattr(
            harness.probe,
            "signal",
            SimpleNamespace(
                SIGTERM=signal.SIGTERM,
                SIGALRM=999,
                SIG_IGN=signal.SIG_IGN,
                signal=lambda *_: None,
                alarm=lambda *_: None,
            ),
        )
    assert harness.probe.main(private, "mcp") == 1
    assert observed == [["Read(secret/**)", "WebSearch"]] * 2
    assert profile.read_bytes() == original


@pytest.mark.skipif(os.name != "posix", reason="macOS probe uses POSIX signals and permissions")
@pytest.mark.parametrize("capture_failure", [False, True])
def test_task_diagnostics_preserve_report_and_independent_errors(
    harness, tasks, monkeypatch, capture_failure
):
    private = harness.root / "private"
    private.mkdir(mode=0o700)
    evidence = harness.probe.EVIDENCE
    (evidence / "configuration.json").write_text(json.dumps({"label": harness.probe.MODEL}))
    task = None
    transcript = tasks.session_root() / "org/account/projects/session/current.jsonl"
    transcript.parent.mkdir(parents=True)
    if capture_failure:
        (evidence / "file/native-session-0.jsonl").mkdir(parents=True)

    def native_ui(args, **kwargs):
        if Path(args[0]).name == "desktop-ui":
            raise OSError("Accessibility unavailable test-bearer")
        return subprocess.CompletedProcess(args, 0)

    def launch_native(*args, **kwargs):
        nonlocal task
        task = json.loads((evidence / "file/task.json").read_text())
        transcript.write_bytes(task["prompt"].encode("utf-8") + b" test-bearer \xff")
        modified = transcript.stat().st_mtime + 60
        os.utime(transcript, (modified, modified))
        return SimpleNamespace(terminate=lambda: None, wait=lambda **kwargs: 0, poll=lambda: 0)

    # Native app and Accessibility require macOS; task setup and diagnostic capture stay real.
    monkeypatch.setattr(
        harness.probe, "process", SimpleNamespace(run=native_ui, popen=launch_native)
    )
    monkeypatch.setitem(sys.modules, "tasks", tasks)
    monkeypatch.setitem(sys.modules, harness.probe.__name__, harness.probe)
    monkeypatch.setattr(
        harness.probe, "sys", SimpleNamespace(platform="darwin", modules=sys.modules)
    )
    handlers = {sig: signal.getsignal(sig) for sig in (signal.SIGTERM, signal.SIGALRM)}
    assert harness.probe.main(private, "file") == 1
    report = json.loads((evidence / "file/result.json").read_text())
    assert report["passed"] is False
    assert report["responseAsserted"] is False
    assert report["error"] == "Accessibility unavailable [REDACTED]"
    assert report["captureError"] == "Accessibility unavailable [REDACTED]"
    if capture_failure:
        assert "native-session-0.jsonl" in report["sessionCaptureError"]
    else:
        assert "sessionCaptureError" not in report
        assert (evidence / "file/native-session-0.jsonl").read_text() == (
            task["prompt"] + " [REDACTED] \ufffd"
        )
    assert harness.probe.EVIDENCE == evidence
    assert {sig: signal.getsignal(sig) for sig in handlers} == handlers
    assert signal.alarm(0) == 0


def test_macos_file_fixture_keeps_answer_out_of_prompt(tasks, tmp_path):
    task = tasks.prepare_task("file", SimpleNamespace(TEMP=tmp_path))
    assert Path(task["expectedFile"]).read_text() == task["expected"]
    assert task["expected"] not in task["prompt"]
    assert Path(task["expectedFile"]).parent == Path(task["folder"])


@pytest.mark.parametrize("listing", ["id", "pluginId", "name"])
@pytest.mark.parametrize("failure", [None, "exit", "outcome", "disabled"])
def test_macos_skill_install_checks_native_result(tasks, tmp_path, monkeypatch, listing, failure):
    account = tasks.session_root() / "org/account"
    account.mkdir(parents=True)
    (account / "cowork_account_settings.json").write_text("{}")
    logs = {}
    plugin = {"enabled": failure != "disabled", "installPath": str(tmp_path / "installed")}
    if listing == "name":
        plugin.update(name="cowork-probe", marketplace="cowork-probe-marketplace")
    else:
        plugin[listing] = tasks.PLUGIN_ID

    def native_plugin(args, **kwargs):
        assert kwargs["env"]["CLAUDE_CONFIG_DIR"] == str(account)
        result = {"outcome": "failed" if failure == "outcome" else "ok"}
        if args[1:3] == ["plugin", "list"]:
            result = {"data": {"plugins": [plugin]}}
        return subprocess.CompletedProcess(
            args,
            1 if failure == "exit" else 0,
            stdout=json.dumps(result) if kwargs.get("text") else json.dumps(result).encode(),
            stderr="diagnostic outside JSON" if kwargs.get("text") else b"diagnostic outside JSON",
        )

    # Native plugin installation is unavailable on Linux; fixture creation and validation stay real.
    monkeypatch.setattr(tasks.shutil, "which", lambda _: "/installed/claude")
    monkeypatch.setattr(tasks, "process", SimpleNamespace(run=native_plugin))
    desktop = SimpleNamespace(TEMP=tmp_path, save=logs.__setitem__)
    if failure:
        with pytest.raises(RuntimeError):
            tasks.prepare_task("skill", desktop)
        return
    task = tasks.prepare_task("skill", desktop)
    source = tmp_path / "cowork-probe-marketplace/plugins/cowork-probe/skills/probe-summary"
    assert (source / "references/facts.txt").read_text() == task["expected"]
    assert task["expected"] not in task["prompt"]
    assert task["expected"] not in (source / "SKILL.md").read_text()
    assert task["expectedFile"] == str(
        tmp_path / "installed/skills/probe-summary/references/facts.txt"
    )
    assert "diagnostic outside JSON" in logs["skill-install-3.txt"]


@pytest.mark.parametrize(
    "copies, matches_source, found",
    [(0, True, False), (1, True, True), (1, False, False), (2, True, None), (2, False, False)],
)
def test_macos_skill_runtime_copy_must_match_installed_fixture(
    tasks, tmp_path, copies, matches_source, found
):
    source = tmp_path / "installed/skills/probe-summary/references/facts.txt"
    source.parent.mkdir(parents=True)
    source.write_text("unique-fixture-value")
    (source.parents[1] / "SKILL.md").write_text("Read references/facts.txt")
    runtime = tmp_path / "claude-hostloop-plugins"
    for index in range(copies):
        path = runtime / f"copy-{index}/1.0.0/skills/probe-summary/references/facts.txt"
        path.parent.mkdir(parents=True)
        path.write_bytes(source.read_bytes())
        (path.parents[1] / "SKILL.md").write_text(
            "Read references/facts.txt" if matches_source else "Different skill"
        )
    task = {"capability": "skill", "expectedFile": str(source)}
    if found is None:
        with pytest.raises(RuntimeError, match="Ambiguous"):
            tasks.runtime_task(task, runtime)
        return
    result = tasks.runtime_task(task, runtime)
    expected = runtime / "copy-0/1.0.0/skills/probe-summary/references/facts.txt"
    assert result == ({**task, "expectedFile": str(expected)} if found else None)


def test_macos_skill_runtime_copy_waits_for_partial_copy(tasks, tmp_path):
    source = tmp_path / "installed/skills/probe-summary/references/facts.txt"
    source.parent.mkdir(parents=True)
    source.write_text("unique-fixture-value")
    (source.parents[1] / "SKILL.md").write_text("Read references/facts.txt")
    runtime = tmp_path / "claude-hostloop-plugins"
    copy = runtime / "copy/1.0.0/skills/probe-summary/references/facts.txt"
    copy.parent.mkdir(parents=True)
    copy.write_bytes(source.read_bytes())
    task = {"capability": "skill", "expectedFile": str(source)}
    assert tasks.runtime_task(task, runtime) is None
    (copy.parents[1] / "SKILL.md").write_text("Read references/facts.txt")
    assert tasks.runtime_task(task, runtime)["expectedFile"] == str(copy)


def _mcp_profile(tmp_path, servers):
    library = tmp_path / "Library/Application Support/Claude-3p/configLibrary"
    library.mkdir(parents=True)
    (library / "5b36a0b9-b56d-47cf-b6a4-0904e0bc14f6.json").write_text(
        json.dumps({"managedMcpServers": servers})
    )


WEB_SEARCH_PROXY = {
    "name": "web_search",
    "transport": "stdio",
    "args": [
        "mcp-proxy",
        "--url",
        "https://workspace.example/ai-gateway/mcp-services/system.ai.web_search",
    ],
}


@pytest.mark.parametrize(
    ("servers", "error"),
    [
        ([WEB_SEARCH_PROXY], None),
        ([], "missing the web_search connector"),
        ([WEB_SEARCH_PROXY, WEB_SEARCH_PROXY], "missing the web_search connector"),
        ([{**WEB_SEARCH_PROXY, "transport": "http"}], "does not proxy"),
        (
            [{**WEB_SEARCH_PROXY, "args": ["mcp-proxy", "--url", "https://other.example/x"]}],
            "does not proxy",
        ),
        ([{**WEB_SEARCH_PROXY, "args": ["mcp-proxy"]}], "does not proxy"),
    ],
)
def test_macos_mcp_task_requires_the_configured_web_search_connector(
    tasks, tmp_path, monkeypatch, servers, error
):
    monkeypatch.setenv("UCODE_TEST_WORKSPACE", "https://workspace.example/")
    _mcp_profile(tmp_path, servers)
    saved = {}

    def connect_check(args, **kwargs):
        assert Path(args[1]).name == "mcp-connect-check.py"
        return subprocess.CompletedProcess(args, 0, stdout='{"fullEnvironment": {}}', stderr="")

    # The connector check starts a live proxy; its result is diagnostic only.
    monkeypatch.setattr(tasks, "process", SimpleNamespace(run=connect_check))
    desktop = SimpleNamespace(save=saved.__setitem__)
    if error:
        with pytest.raises(RuntimeError, match=error):
            tasks.prepare_task("mcp", desktop)
        return
    task = tasks.prepare_task("mcp", desktop)
    assert saved["mcp-connect.json"] == '{"fullEnvironment": {}}'
    assert (task["mcpServer"], task["mcpTool"]) == ("web_search", "web_search")
    assert task["prompt"].split(". ", 1)[1] == tasks.FIXTURE["prompts"]["mcp"]


@pytest.mark.parametrize("enabled", [True, False])
def test_macos_configure_selects_the_mcp_service_only_when_enabled(monkeypatch, enabled):
    if enabled:
        monkeypatch.setenv("UG_COWORK_MCP", "true")
    else:
        monkeypatch.delenv("UG_COWORK_MCP", raising=False)
    spec = importlib.util.spec_from_file_location("macos_cowork_probe_mcp", SCRIPTS / "probe.py")
    probe = importlib.util.module_from_spec(spec)
    monkeypatch.syspath_prepend(str(SCRIPTS))
    monkeypatch.setenv("RUNNER_TEMP", "/tmp")
    spec.loader.exec_module(probe)
    assert probe.MCP_SERVICE == ("system.ai.web_search" if enabled else "")


@pytest.mark.parametrize("label", [None, "Allow once", "Always allow"])
def test_macos_mcp_task_approves_a_connector_prompt(tasks, label, monkeypatch):
    rows = [["AXButton", label, "", "", "", "1", "0"]] if label else []
    clicks, report = [], {}

    def ui(*args, **kwargs):
        if args[0] == "snapshot":
            return json.dumps(rows)
        clicks.append(args[1])
        return "clicked"

    tasks.approve_tool_permission(SimpleNamespace(ui=ui), report)
    assert clicks == ([label] if label else [])
    assert report.get("toolPermission") == label


def test_macos_mcp_task_retries_when_the_prompt_closes_before_the_click(tasks):
    def ui(*args, **kwargs):
        if args[0] == "snapshot":
            return json.dumps([["AXButton", "Allow once", "", "", "", "1", "0"]])
        raise RuntimeError("no such control")

    report = {}
    tasks.approve_tool_permission(SimpleNamespace(ui=ui), report)
    assert "toolPermission" not in report


def test_macos_mcp_task_saves_recent_desktop_logs(tasks, tmp_path):
    logs = tmp_path / "Library/Logs/Claude-3p"
    logs.mkdir(parents=True)
    (logs / "mcp-server-web_search.log").write_text("x" * 10 + "connector started")
    old = logs / "main.log"
    old.write_text("stale")
    os.utime(old, (0, 0))
    proxy = tmp_path / ".ucode/mcp-proxy/session"
    proxy.mkdir(parents=True)
    (proxy / "backend.log").write_text("backend error")
    (proxy / "transport.log").write_text("current trace")
    (proxy / "transport.log.1").write_text("previous trace")
    (proxy / "transport.log.2").write_text("unrelated trace")
    saved = {}
    tasks.capture_desktop_logs(SimpleNamespace(save=saved.__setitem__), started=1)
    assert saved == {
        "desktop-log-Library-Logs-Claude-3p-mcp-server-web_search.log": "x" * 10
        + "connector started",
        "desktop-log-.ucode-mcp-proxy-session-backend.log": "backend error",
        "desktop-log-.ucode-mcp-proxy-session-transport.log": "current trace",
        "desktop-log-.ucode-mcp-proxy-session-transport.log.1": "previous trace",
    }


def test_macos_desktop_log_save_failure_is_not_swallowed(tasks, tmp_path):
    logs = tmp_path / "Library/Logs/Claude-3p"
    logs.mkdir(parents=True)
    (logs / "main.log").write_text("recent")

    def save(name, text):
        raise OSError("No space left on device")

    with pytest.raises(OSError, match="No space left"):
        tasks.capture_desktop_logs(SimpleNamespace(save=save), started=1)


@pytest.mark.parametrize("source", ["bearer", "bearer_command"])
def test_desktop_pat_is_minted_with_the_jobs_bearer_or_bearer_command(
    monkeypatch, tmp_path, source
):
    pat_script = runpy.run_path(str(SCRIPTS.parent / "desktop-pat.py"))
    monkeypatch.setenv("UCODE_TEST_WORKSPACE", "https://workspace.example/")
    monkeypatch.delenv("DATABRICKS_BEARER", raising=False)
    monkeypatch.delenv("DATABRICKS_BEARER_COMMAND", raising=False)
    if source == "bearer":
        monkeypatch.setenv("DATABRICKS_BEARER", "job-bearer")
    else:
        # The staging lane has no static bearer, only a command that mints one per call.
        mint = tmp_path / "mint.py"
        mint.write_text("print('job-bearer')\n")
        monkeypatch.setenv("DATABRICKS_BEARER_COMMAND", f'"{sys.executable}" "{mint}"')
    sent = []

    class Response(io.BytesIO):
        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

    def urlopen(request, timeout):
        sent.append((request.full_url, request.get_header("Authorization")))
        return Response(b'{"token_value": "dapi-new", "token_info": {"token_id": "token-1"}}')

    # The Tokens API needs a live workspace; the bearer lookup stays real.
    monkeypatch.setattr(pat_script["urllib"].request, "urlopen", urlopen)
    pat_script["create"](tmp_path / "databrickscfg", "desktop-ci", tmp_path / "pat-id")
    assert sent == [("https://workspace.example/api/2.0/token/create", "Bearer job-bearer")]


def test_desktop_pat_profile_is_minted_on_disk_and_revoked(monkeypatch, tmp_path):
    pat_script = runpy.run_path(str(SCRIPTS.parent / "desktop-pat.py"))
    monkeypatch.setenv("UCODE_TEST_WORKSPACE", "https://workspace.example/")
    monkeypatch.setenv("DATABRICKS_BEARER", "issuer-bearer")
    calls = []

    def workspace_api(path, payload, **kwargs):
        calls.append((path, payload))
        if path.endswith("/create"):
            return {"token_value": "dapi-new", "token_info": {"token_id": "token-1"}}
        return {}

    # The Tokens API needs a live workspace; profile and state handling stay real.
    monkeypatch.setitem(pat_script["create"].__globals__, "call", workspace_api)
    config, state = tmp_path / "databrickscfg", tmp_path / "pat-id"
    pat_script["create"](config, "desktop-ci", state)
    assert config.read_text() == (
        "[desktop-ci]\nhost = https://workspace.example\nauth_type = pat\ntoken = dapi-new\n"
    )
    if os.name == "posix":
        assert stat.S_IMODE(config.stat().st_mode) == 0o600
    assert state.read_text() == "token-1"
    assert "token-1" not in config.read_text()
    pat_script["revoke"](state)
    pat_script["revoke"](state)
    assert calls == [
        ("/api/2.0/token/create", {"lifetime_seconds": 7200, "comment": "ug-ci-cowork-desktop"}),
        ("/api/2.0/token/delete", {"token_id": "token-1"}),
    ]
    assert not state.exists()


def test_desktop_pat_revoke_retries_a_dropped_connection(monkeypatch, tmp_path):
    pat_script = runpy.run_path(str(SCRIPTS.parent / "desktop-pat.py"))
    calls = []

    def workspace_api(path, payload, **kwargs):
        calls.append((path, payload))
        if len(calls) == 1:
            raise pat_script["urllib"].error.URLError(ssl.SSLEOFError("EOF"))
        return {}

    # The Tokens API needs a live workspace; retry and state handling stay real.
    monkeypatch.setitem(pat_script["revoke"].__globals__, "call", workspace_api)
    monkeypatch.setattr(pat_script["time"], "sleep", lambda seconds: None)
    state = tmp_path / "pat-id"
    state.write_text("token-1")
    pat_script["revoke"](state)
    assert calls == [("/api/2.0/token/delete", {"token_id": "token-1"})] * 2
    assert not state.exists()


@pytest.mark.parametrize("status", [401, 403])
def test_desktop_pat_revoke_does_not_retry_an_api_rejection(monkeypatch, tmp_path, status):
    pat_script = runpy.run_path(str(SCRIPTS.parent / "desktop-pat.py"))
    error = pat_script["urllib"].error
    calls = []

    def workspace_api(path, payload, **kwargs):
        calls.append(path)
        raise error.HTTPError(path, status, "secret", {}, None)

    monkeypatch.setitem(pat_script["revoke"].__globals__, "call", workspace_api)
    state = tmp_path / "pat-id"
    state.write_text("token-1")
    with pytest.raises(RuntimeError) as failure:
        pat_script["revoke"](state)
    assert calls == ["/api/2.0/token/delete"]
    assert state.read_text() == "token-1"
    assert f"HTTP {status}" in str(failure.value) and "1 attempt(s)" in str(failure.value)
    assert "secret" not in str(failure.value)


@pytest.mark.parametrize(
    ("code", "body"),
    [
        (
            code,
            b'{"error_code":"RESOURCE_DOES_NOT_EXIST",'
            b'"message":"No valid token with ID token-1 found."}',
        )
        for code in (400, 404)
    ],
)
@pytest.mark.parametrize("truncated", [False, True])
def test_desktop_pat_revoke_retry_accepts_a_token_already_deleted(
    monkeypatch, tmp_path, code, body, truncated
):
    pat_script = runpy.run_path(str(SCRIPTS.parent / "desktop-pat.py"))
    error = pat_script["urllib"].error
    calls = []
    responses = []
    state = tmp_path / "pat-id"

    class TruncatedBody(io.BytesIO):
        def read(self, size=-1):
            raise pat_script["http"].client.IncompleteRead(b"partial-secret")

    def workspace_api(path, payload, **kwargs):
        calls.append(path)
        assert state.exists()
        if len(calls) == 1:
            raise error.URLError(ssl.SSLEOFError("EOF"))
        if truncated and len(calls) == 2:
            response = TruncatedBody()
        else:
            if truncated:
                assert responses[0].closed
            response = io.BytesIO(body)
        responses.append(response)
        raise error.HTTPError(path, code, "Not found", {}, response)

    monkeypatch.setitem(pat_script["revoke"].__globals__, "call", workspace_api)
    monkeypatch.setattr(pat_script["time"], "sleep", lambda seconds: None)
    state.write_text("token-1")
    pat_script["revoke"](state)
    assert calls == ["/api/2.0/token/delete"] * (3 if truncated else 2)
    assert all(response.closed for response in responses)
    assert not state.exists()


def test_desktop_pat_first_revoke_reports_a_missing_token(monkeypatch, tmp_path):
    pat_script = runpy.run_path(str(SCRIPTS.parent / "desktop-pat.py"))
    error = pat_script["urllib"].error

    def workspace_api(path, payload, **kwargs):
        raise error.HTTPError(path, 404, "Not found", {}, io.BytesIO(b"{}"))

    monkeypatch.setitem(pat_script["revoke"].__globals__, "call", workspace_api)
    state = tmp_path / "pat-id"
    state.write_text("token-1")
    with pytest.raises(RuntimeError, match=r"HTTPError \(HTTP 404\)"):
        pat_script["revoke"](state)
    assert state.exists()


def test_bearer_token_retries_a_dropped_connection(monkeypatch, capsys):
    bearer = runpy.run_path(str(SCRIPTS.parent / "bearer-token.py"))
    monkeypatch.setenv("UCODE_TEST_WORKSPACE", "https://workspace.example/")
    monkeypatch.setenv("DATABRICKS_CLIENT_ID", "client")
    monkeypatch.setenv("DATABRICKS_CLIENT_SECRET", "secret")
    urls = []

    class Response(io.BytesIO):
        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

    def urlopen(request, timeout):
        urls.append(request.full_url)
        if len(urls) < 3:
            raise bearer["urllib"].error.URLError(ssl.SSLEOFError("EOF"))
        return Response(b'{"access_token": "fresh-token"}')

    # The OIDC endpoint needs a live workspace; the retry loop stays real.
    monkeypatch.setattr(bearer["urllib"].request, "urlopen", urlopen)
    monkeypatch.setattr(bearer["time"], "sleep", lambda seconds: None)
    bearer["main"]()
    assert urls == ["https://workspace.example/oidc/v1/token"] * 3
    assert capsys.readouterr().out == "fresh-token\n"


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


@pytest.mark.parametrize(
    "label, visible",
    [
        ("Read invoice · claude-haiku-5-5", True),
        ("Read invoice · system.ai.claude-haiku-5-5", True),
        ("Smart Router · Selected: system.ai.claude-haiku-5-5 · Reason: A clear target", True),
        ("Read invoice · claude-sonnet-5-5", False),
        ("Read invoice · claude-haiku-5-50", False),
        ("Read invoice · claude-haiku-5-5-other", False),
        ("claude-haiku-5-5", False),
        (None, False),
    ],
)
def test_native_routing_display_matches_selected_model(tasks, tmp_path, label, visible):
    decision = {
        "tool_use_id": "child-one",
        "selected_model": "system.ai.claude-haiku-5-5",
        "rationale": "This task has a clear target and limited scope.",
    }
    rows = [] if label is None else [["AXButton", label, "", "", "", "1", "0"]]
    (tmp_path / "response-ui.json").write_text(json.dumps(rows))
    transcript = tmp_path / "session.jsonl"
    transcript.write_text(
        json.dumps(
            {
                "message": {
                    "content": [
                        {"id": "child-one", "name": "Agent", "input": {"description": label}}
                    ]
                }
            }
        )
        + "\n"
    )
    desktop = SimpleNamespace(EVIDENCE=tmp_path)
    result = {"routingDecisions": [decision], "transcript": str(transcript)}
    if visible:
        tasks.assert_routing_display(desktop, result)
    else:
        with pytest.raises(RuntimeError, match="child-one"):
            tasks.assert_routing_display(desktop, result, timeout=0)


@pytest.mark.parametrize(
    "cards,late_cards,visible",
    [
        (0, None, False),
        (1, None, False),
        (2, None, True),
        (0, 2, True),
        (1, 2, True),
        (0, 1, False),
    ],
)
def test_routing_display_requires_a_card_for_each_child(
    tasks, tmp_path, monkeypatch, cards, late_cards, visible
):
    model = "system.ai.claude-haiku-5-5"
    label = "Read invoice · Team Haiku"
    transcript = tmp_path / "session.jsonl"
    transcript.write_text(
        json.dumps(
            {
                "message": {
                    "content": [
                        {"id": tool, "name": "Agent", "input": {"description": label}}
                        for tool in ("child-one", "child-two")
                    ]
                }
            }
        )
        + "\n"
    )
    snapshot = [["AXButton", label, "", "", "", "1", "0"]] * cards
    snapshot.append(["AXStaticText", label, "", "", "", "1", "0"])
    for filename in ("response-ui.json", "agent-activity-ui.json"):
        (tmp_path / filename).write_text(json.dumps(snapshot))
    result = {
        "transcript": str(transcript),
        "routingDecisions": [
            {"tool_use_id": tool, "selected_model": model, "display_model": "Team Haiku"}
            for tool in ("child-one", "child-two")
        ],
    }
    now = 0

    def advance(seconds):
        nonlocal now
        now += seconds

    def native_ui(*args, **kwargs):
        if now < 1:
            raise subprocess.TimeoutExpired("native snapshot", 1)
        rows = snapshot if now < 2 else [["AXButton", label, "", "", "", "1", "0"]] * late_cards
        return json.dumps(rows)

    # Only macOS Accessibility and elapsed time are controlled; real card counts stay required.
    monkeypatch.setattr(tasks, "time", SimpleNamespace(monotonic=lambda: now, sleep=advance))
    desktop = SimpleNamespace(
        EVIDENCE=tmp_path,
        ui=native_ui,
        save=lambda name, text: (tmp_path / name).write_text(text),
    )
    timeout = 3 if late_cards is not None else 0
    if visible:
        tasks.assert_routing_display(desktop, result, timeout=timeout)
        if late_cards is not None:
            captured = json.loads((tmp_path / "agent-display-ui.json").read_text())
            assert sum(row[0] == "AXButton" for row in captured) == late_cards
    else:
        with pytest.raises(RuntimeError, match="child-one"):
            tasks.assert_routing_display(desktop, result, timeout=timeout)


def test_bearer_deadline_bounds_attempt_timeouts_and_backoff(monkeypatch, capsys):
    bearer = runpy.run_path(str(SCRIPTS.parent / "bearer-token.py"))
    monkeypatch.setenv("UCODE_TEST_WORKSPACE", "https://workspace.example")
    monkeypatch.setenv("DATABRICKS_CLIENT_ID", "client")
    monkeypatch.setenv("DATABRICKS_CLIENT_SECRET", "sensitive")
    now = [0.0]
    timeouts = []

    def monotonic():
        return now[0]

    def sleep(seconds):
        now[0] += seconds

    def timeout(request, timeout):
        timeouts.append(timeout)
        now[0] += timeout
        raise TimeoutError("sensitive token-value")

    # The fake clock and network exercise the real retry policy without wall-clock delays.
    monkeypatch.setitem(
        bearer["main"].__globals__, "time", SimpleNamespace(monotonic=monotonic, sleep=sleep)
    )
    monkeypatch.setattr(bearer["urllib"].request, "urlopen", timeout)
    assert bearer["main"]() == 1
    output = capsys.readouterr()
    assert output.out == ""
    assert "3 attempt(s)" in output.err and "TimeoutError" in output.err
    assert "sensitive" not in output.err and "token-value" not in output.err
    assert len(timeouts) == 3 and timeouts[-1] < timeouts[0]
    assert now[0] <= 12 < 15


@pytest.mark.parametrize("status", [401, 403])
def test_bearer_auth_rejection_is_not_retried(monkeypatch, capsys, status):
    bearer = runpy.run_path(str(SCRIPTS.parent / "bearer-token.py"))
    monkeypatch.setenv("UCODE_TEST_WORKSPACE", "https://workspace.example")
    monkeypatch.setenv("DATABRICKS_CLIENT_ID", "client")
    monkeypatch.setenv("DATABRICKS_CLIENT_SECRET", "secret")
    calls = []

    def denied(request, timeout):
        calls.append(request.full_url)
        raise bearer["urllib"].error.HTTPError(request.full_url, status, "secret", {}, None)

    monkeypatch.setattr(bearer["urllib"].request, "urlopen", denied)
    assert bearer["main"]() == 1
    output = capsys.readouterr()
    assert len(calls) == 1 and output.out == ""
    assert f"HTTP {status}" in output.err and "1 attempt(s)" in output.err
    assert "secret" not in output.err


def test_bearer_retries_503_then_succeeds(monkeypatch, capsys):
    bearer = runpy.run_path(str(SCRIPTS.parent / "bearer-token.py"))
    monkeypatch.setenv("UCODE_TEST_WORKSPACE", "https://workspace.example")
    monkeypatch.setenv("DATABRICKS_CLIENT_ID", "client")
    monkeypatch.setenv("DATABRICKS_CLIENT_SECRET", "secret")
    calls = []

    def response(request, timeout):
        calls.append(request.full_url)
        if len(calls) == 1:
            raise bearer["urllib"].error.HTTPError(request.full_url, 503, "secret", {}, None)
        return io.BytesIO(b'{"access_token":"fresh-token"}')

    monkeypatch.setattr(bearer["urllib"].request, "urlopen", response)
    monkeypatch.setattr(bearer["time"], "sleep", lambda _: None)
    bearer["main"]()
    output = capsys.readouterr()
    assert len(calls) == 2 and output.out == "fresh-token\n" and not output.err


@pytest.mark.parametrize("resolver_error", ["EAI_NONAME", "EAI_AGAIN"])
@pytest.mark.parametrize("failures", [1, 3])
def test_desktop_pat_create_retries_only_dns_before_writing_state(
    monkeypatch, tmp_path, resolver_error, failures
):
    pat = runpy.run_path(str(SCRIPTS.parent / "desktop-pat.py"))
    calls, waits = [], []
    config, state = tmp_path / "config", tmp_path / "state"
    failure = pat["urllib"].error.URLError(
        socket.gaierror(getattr(socket, resolver_error), "lookup failed")
    )

    def request(path, payload, **kwargs):
        calls.append(path)
        assert not config.exists() and not state.exists()
        if len(calls) <= failures:
            raise failure
        return {"token_info": {"token_id": "id"}, "token_value": "test-token"}

    # The workspace API is external; creation retries and credential-file writes stay real.
    monkeypatch.setenv("UCODE_TEST_WORKSPACE", "https://workspace.example")
    monkeypatch.setitem(pat["create"].__globals__, "call", request)
    monkeypatch.setattr(pat["time"], "sleep", waits.append)
    if failures == 3:
        with pytest.raises(pat["urllib"].error.URLError) as raised:
            pat["create"](config, "desktop-ci", state)
        assert raised.value is failure
        assert not config.exists() and not state.exists()
    else:
        pat["create"](config, "desktop-ci", state)
        assert state.read_text() == "id"
        assert "token = test-token" in config.read_text()
    assert len(calls) == min(failures + 1, 3)
    assert waits == ([2] if failures == 1 else [2, 4])


@pytest.mark.parametrize("reason", ["dropped", "timeout", "tls", "http503"])
def test_desktop_pat_create_never_retries_ambiguous_failure(monkeypatch, tmp_path, reason):
    pat = runpy.run_path(str(SCRIPTS.parent / "desktop-pat.py"))
    calls = []
    failure = {
        "dropped": pat["urllib"].error.URLError("response dropped"),
        "timeout": pat["urllib"].error.URLError(TimeoutError("timed out")),
        "tls": pat["urllib"].error.URLError(ssl.SSLEOFError("EOF")),
        "http503": pat["urllib"].error.HTTPError(
            "https://workspace.example", 503, "failed", {}, None
        ),
    }[reason]

    def request(path, payload, **kwargs):
        calls.append(path)
        raise failure

    monkeypatch.setitem(pat["create"].__globals__, "call", request)
    with pytest.raises(pat["urllib"].error.URLError):
        pat["create"](tmp_path / "config", "desktop-ci", tmp_path / "state")
    assert len(calls) == 1 and not (tmp_path / "state").exists()


def test_desktop_pat_revoke_exhaustion_is_redacted_and_preserves_state(monkeypatch, tmp_path):
    pat = runpy.run_path(str(SCRIPTS.parent / "desktop-pat.py"))
    calls = []

    def request(path, payload, **kwargs):
        calls.append(path)
        raise pat["urllib"].error.HTTPError(path, 503, "secret", {}, None)

    monkeypatch.setitem(pat["revoke"].__globals__, "call", request)
    monkeypatch.setattr(pat["time"], "sleep", lambda _: None)
    state = tmp_path / "state"
    state.write_text("id")
    with pytest.raises(RuntimeError) as error:
        pat["revoke"](state)
    assert len(calls) == 3 and state.exists()
    assert "3 attempt(s)" in str(error.value) and "HTTP 503" in str(error.value)
    assert "secret" not in str(error.value)


def test_bearer_deadline_interrupts_a_stuck_network_call(monkeypatch, capsys):
    import threading

    bearer = runpy.run_path(str(SCRIPTS.parent / "bearer-token.py"))
    monkeypatch.setenv("UCODE_TEST_WORKSPACE", "https://workspace.example")
    monkeypatch.setenv("DATABRICKS_CLIENT_ID", "client")
    monkeypatch.setenv("DATABRICKS_CLIENT_SECRET", "secret")
    release = threading.Event()
    entered = threading.Event()

    def blocked(request, timeout):
        entered.set()
        release.wait(2)
        raise TimeoutError("secret")

    monkeypatch.setattr(bearer["urllib"].request, "urlopen", blocked)
    monkeypatch.setitem(bearer["main"].__globals__, "TOTAL_TIMEOUT", 0.2)
    try:
        assert bearer["main"]() == 1
        assert entered.is_set()
        output = capsys.readouterr()
        assert not output.out and "TimeoutError (deadline)" in output.err
        assert "1 attempt(s)" in output.err and "secret" not in output.err
    finally:
        release.set()


@pytest.mark.parametrize(
    ("code", "body"),
    [
        (404, b"{}"),
        (404, b'{"error_code":"NOT_FOUND","message":"Endpoint /api/2.0/token/delete not found"}'),
        (
            404,
            b'{"error_code":"RESOURCE_DOES_NOT_EXIST","message":"Endpoint /api/2.0/token/delete not found"}',
        ),
        (
            400,
            b'{"error_code":"RESOURCE_DOES_NOT_EXIST","message":"No valid token with ID other found."}',
        ),
    ],
)
def test_desktop_pat_revoke_keeps_state_for_ambiguous_missing_resource(
    monkeypatch, tmp_path, code, body
):
    pat = runpy.run_path(str(SCRIPTS.parent / "desktop-pat.py"))
    calls = []

    def request(path, payload, **kwargs):
        calls.append(path)
        if len(calls) == 1:
            raise pat["urllib"].error.URLError(ConnectionResetError("dropped"))
        raise pat["urllib"].error.HTTPError(path, code, "not found", {}, io.BytesIO(body))

    monkeypatch.setitem(pat["revoke"].__globals__, "call", request)
    monkeypatch.setattr(pat["time"], "sleep", lambda _: None)
    state = tmp_path / "state"
    state.write_text("token-1")
    with pytest.raises(RuntimeError, match="HTTPError"):
        pat["revoke"](state)
    assert len(calls) == 2 and state.read_text() == "token-1"


@pytest.mark.parametrize("status", [429, 500, 503, 599])
def test_desktop_pat_revoke_retries_rate_limiting_and_server_errors(monkeypatch, tmp_path, status):
    pat = runpy.run_path(str(SCRIPTS.parent / "desktop-pat.py"))
    calls = []

    def request(path, payload, **kwargs):
        calls.append(path)
        if len(calls) == 1:
            raise pat["urllib"].error.HTTPError(path, status, "rate limit", {}, None)
        return {}

    monkeypatch.setitem(pat["_revoke_with_retries"].__globals__, "call", request)
    monkeypatch.setattr(pat["time"], "sleep", lambda _: None)
    state = tmp_path / "state"
    state.write_text("token-1")
    pat["revoke"](state)
    assert len(calls) == 2 and not state.exists()


def test_desktop_pat_revoke_total_deadline_bounds_retry_budget(monkeypatch, tmp_path):
    pat = runpy.run_path(str(SCRIPTS.parent / "desktop-pat.py"))
    now = [0.0]
    deadlines = []

    def request(path, payload, *, deadline):
        deadlines.append(deadline)
        now[0] += min(20, deadline - now[0])
        raise TimeoutError("secret")

    def sleep(seconds):
        now[0] += seconds

    fake_clock = SimpleNamespace(monotonic=lambda: now[0], sleep=sleep)
    monkeypatch.setitem(pat["revoke"].__globals__, "time", fake_clock)
    monkeypatch.setitem(pat["revoke"].__globals__, "call", request)
    state = tmp_path / "state"
    state.write_text("token-1")
    with pytest.raises(RuntimeError) as error:
        pat["revoke"](state)
    assert state.exists() and len(deadlines) == 2
    assert now[0] <= 45 and "2 attempt(s)" in str(error.value)
    assert "TimeoutError" in str(error.value) and "secret" not in str(error.value)


def test_desktop_pat_revoke_stuck_call_hits_deadline_without_removing_state(monkeypatch, tmp_path):
    import threading

    pat = runpy.run_path(str(SCRIPTS.parent / "desktop-pat.py"))
    entered, release = threading.Event(), threading.Event()

    def request(path, payload, **kwargs):
        entered.set()
        release.wait(2)
        return {}

    monkeypatch.setitem(pat["revoke"].__globals__, "REVOKE_TOTAL_TIMEOUT", 0.2)
    monkeypatch.setitem(pat["revoke"].__globals__, "call", request)
    state = tmp_path / "state"
    state.write_text("token-1")
    try:
        with pytest.raises(RuntimeError, match="TimeoutError \\(deadline\\)"):
            pat["revoke"](state)
        assert entered.is_set() and state.exists()
    finally:
        release.set()


@pytest.mark.parametrize("status", [429, 500])
def test_bearer_non_retryable_http_status_fails_immediately(monkeypatch, capsys, status):
    bearer = runpy.run_path(str(SCRIPTS.parent / "bearer-token.py"))
    monkeypatch.setenv("UCODE_TEST_WORKSPACE", "https://workspace.example")
    monkeypatch.setenv("DATABRICKS_CLIENT_ID", "service-principal-id")
    monkeypatch.setenv("DATABRICKS_CLIENT_SECRET", "secret")
    calls = []

    def denied(request, timeout):
        calls.append(request.full_url)
        raise bearer["urllib"].error.HTTPError(request.full_url, status, "secret", {}, None)

    monkeypatch.setattr(bearer["urllib"].request, "urlopen", denied)
    assert bearer["main"]() == 1
    output = capsys.readouterr()
    assert len(calls) == 1 and output.out == ""
    assert f"HTTP {status}" in output.err and "1 attempt(s)" in output.err
    assert "secret" not in output.err


def test_desktop_pat_truncated_absence_exhausts_retries_and_keeps_state(monkeypatch, tmp_path):
    pat = runpy.run_path(str(SCRIPTS.parent / "desktop-pat.py"))
    calls = []
    responses = []

    class TruncatedBody(io.BytesIO):
        def read(self, size=-1):
            raise pat["http"].client.IncompleteRead(b"partial-secret")

    def request(path, payload, **kwargs):
        calls.append(path)
        if len(calls) == 1:
            raise pat["urllib"].error.URLError(ConnectionResetError("dropped"))
        response = TruncatedBody()
        responses.append(response)
        raise pat["urllib"].error.HTTPError(path, 404, "missing", {}, response)

    monkeypatch.setitem(pat["revoke"].__globals__, "call", request)
    monkeypatch.setattr(pat["time"], "sleep", lambda _: None)
    state = tmp_path / "state"
    state.write_text("token-1")
    with pytest.raises(RuntimeError) as error:
        pat["revoke"](state)
    assert calls == ["/api/2.0/token/delete"] * 3
    assert state.read_text() == "token-1" and all(response.closed for response in responses)
    assert "3 attempt(s)" in str(error.value) and "IncompleteRead" in str(error.value)
    assert "partial-secret" not in str(error.value)


@pytest.mark.parametrize(("bearer_seconds", "expected_timeout"), [(3, 3), (7, None)])
def test_desktop_pat_call_bounds_timeout_after_bearer_lookup(
    monkeypatch, bearer_seconds, expected_timeout
):
    pat = runpy.run_path(str(SCRIPTS.parent / "desktop-pat.py"))
    now = [39.0]
    timeouts = []

    def token(workspace):
        now[0] += bearer_seconds
        return "issuer"

    def response(request, timeout):
        timeouts.append(timeout)
        return io.BytesIO(b"{}")

    monkeypatch.setenv("UCODE_TEST_WORKSPACE", "https://workspace.example")
    monkeypatch.setitem(pat["call"].__globals__, "get_databricks_token", token)
    monkeypatch.setitem(pat["call"].__globals__, "time", SimpleNamespace(monotonic=lambda: now[0]))
    monkeypatch.setattr(pat["urllib"].request, "urlopen", response)
    if expected_timeout is None:
        with pytest.raises(TimeoutError):
            pat["call"]("/api/2.0/token/delete", {"token_id": "token-1"}, deadline=45)
        assert not timeouts
    else:
        assert pat["call"]("/api/2.0/token/delete", {"token_id": "token-1"}, deadline=45) == {}
        assert timeouts == [expected_timeout]


def test_desktop_pat_non_transient_absence_body_failure_is_not_retried(monkeypatch, tmp_path):
    pat = runpy.run_path(str(SCRIPTS.parent / "desktop-pat.py"))
    calls = []

    class UnreadableBody(io.BytesIO):
        def read(self, size=-1):
            raise PermissionError("private detail")

    response = UnreadableBody()

    def request(path, payload, **kwargs):
        calls.append(path)
        if len(calls) == 1:
            raise pat["urllib"].error.URLError(ConnectionResetError("dropped"))
        raise pat["urllib"].error.HTTPError(path, 404, "missing", {}, response)

    monkeypatch.setitem(pat["revoke"].__globals__, "call", request)
    monkeypatch.setattr(pat["time"], "sleep", lambda _: None)
    state = tmp_path / "state"
    state.write_text("token-1")
    with pytest.raises(RuntimeError) as error:
        pat["revoke"](state)
    assert len(calls) == 2 and state.read_text() == "token-1" and response.closed
    assert "PermissionError" in str(error.value) and "private detail" not in str(error.value)


def test_followup_prompt_paste_preserves_spaces_and_punctuation(tasks, monkeypatch):
    prompt = (
        "Next task abc123. Use the Agent or Task tool.  Keep both spaces.\nReturn only its value."
    )
    copied = []
    pasted = []
    focused = False

    def native_input(args, **kwargs):
        nonlocal focused
        if Path(args[0]).name == "desktop-pointer":
            assert args[3:5] == ["AXTextArea", "Write your prompt to Claude"]
            focused = True
        elif args == ["/usr/bin/pbcopy"]:
            copied.append(kwargs["input"])
        else:
            assert args[0] == "/usr/bin/osascript"
            assert args[-2:] == ["paste", ""]
            if focused:
                pasted.extend(copied)
        return subprocess.CompletedProcess(args, 0, stdout="", stderr="")

    # macOS input is external; verify the complete prompt crosses its clipboard boundary unchanged.
    monkeypatch.setattr(tasks, "process", SimpleNamespace(run=native_input))
    desktop = SimpleNamespace(
        TEMP=Path("/runtime"),
        ui=lambda *args: (
            "123"
            if args == ("pid",)
            else json.dumps([["AXWebArea", "Invoice - Claude", "", "", "", "1", "0"]])
        ),
        wait_for=lambda *args, **kwargs: json.dumps(
            [["AXWebArea", "Invoice - Claude", "", "", "", "1", "0"]]
        ),
        wait_for_followup_prompt=lambda **kwargs: None,
    )
    tasks.type_followup(desktop, prompt, task_page="Invoice - Claude")
    assert pasted == [prompt]


@pytest.mark.parametrize(
    "current_page, recent_count, collapsed, snapshot_failure, invalid, recent_delay",
    [
        pytest.param(
            "File reading subagent task - Claude", 0, False, False, False, False, id="already-open"
        ),
        pytest.param(
            "File reading subagent task - Claude",
            2,
            False,
            False,
            False,
            False,
            id="already-open-duplicate-recents",
        ),
        pytest.param("New task - Claude", 1, False, False, False, False, id="restore-from-home"),
        pytest.param(
            "Other task - Claude", 1, False, False, False, False, id="restore-from-other-task"
        ),
        pytest.param("New task - Claude", 1, True, False, False, False, id="reveal-sidebar"),
        pytest.param("New task - Claude", 2, False, False, True, False, id="ambiguous-recents"),
        pytest.param("New task - Claude", 0, False, False, True, False, id="missing-recent"),
        pytest.param("New task - Claude", 1, False, True, False, False, id="transient-ax-failure"),
        pytest.param("New task - Claude", 1, False, False, False, True, id="recents-still-loading"),
    ],
)
def test_followup_keeps_the_completed_task_after_desktop_returns_home(
    harness,
    tasks,
    monkeypatch,
    current_page,
    recent_count,
    collapsed,
    snapshot_failure,
    invalid,
    recent_delay,
):
    task_page = "File reading subagent task - Claude"
    selected = current_page
    navigation = []
    delivered = []
    sidebar_open = not collapsed
    fail_snapshot = snapshot_failure
    snapshots = 0
    now = [0]

    def native_input(args, **kwargs):
        nonlocal selected, sidebar_open, fail_snapshot, snapshots
        if Path(args[0]).name == "desktop-ui" and args[1] == "snapshot":
            snapshots += 1
            if fail_snapshot:
                fail_snapshot = False
                return subprocess.CompletedProcess(args, 1, stderr="Transient AX snapshot failure")
            return json.dumps(
                [
                    [
                        "AXWindow",
                        task_page if selected == "New task - Claude" else selected,
                        "",
                        "",
                        "",
                        "1",
                        "0",
                    ],
                    ["AXWebArea", selected, "", "", "", "1", "0"],
                    ["AXTextArea", "", "Write your prompt to Claude", "", "", "1", "0"],
                    *(
                        [["AXButton", "", "", "", "File reading subagent task", "1", "0"]]
                        * (
                            recent_count
                            if sidebar_open and (not recent_delay or snapshots > 2)
                            else 0
                        )
                    ),
                    *([] if sidebar_open else [["AXButton", "Show sidebar", "", "", "", "1", "0"]]),
                ]
            )
        if Path(args[0]).name == "desktop-ui" and args[1] == "pid":
            return subprocess.CompletedProcess(args, 0, stdout="123")
        if Path(args[0]).name == "desktop-pointer" and args[3] == "AXButton":
            navigation.append(args[4])
            if args[4] == "Show sidebar":
                sidebar_open = True
            else:
                assert args[4] == "File reading subagent task" and recent_count == 1
                selected = task_page
        elif args[0] == "/usr/bin/osascript":
            delivered.append((selected, args[-1]))
        return subprocess.CompletedProcess(args, 0, stdout="", stderr="")

    def native_process(args, **kwargs):
        result = native_input(args, **kwargs)
        return (
            subprocess.CompletedProcess(args, 0, stdout=result)
            if isinstance(result, str)
            else result
        )

    def advance(seconds):
        now[0] += seconds

    # Only macOS Accessibility/keyboard boundaries are external; task selection and input stay real.
    monkeypatch.setattr(tasks, "process", SimpleNamespace(run=native_process))
    monkeypatch.setattr(harness.probe, "process", SimpleNamespace(run=native_process))
    monkeypatch.setattr(
        harness.probe, "time", SimpleNamespace(monotonic=lambda: now[0], sleep=advance)
    )
    if invalid:
        with pytest.raises(
            RuntimeError,
            match="original Cowork task" if recent_count > 1 else "Timed out waiting",
        ):
            tasks.type_followup(harness.probe, "/smart-router logs", task_page=task_page)
        assert not delivered
    else:
        tasks.type_followup(harness.probe, "/smart-router logs", task_page=task_page)
        assert delivered == [(task_page, "/smart-router logs")]
        assert navigation == (
            []
            if current_page == task_page
            else (["Show sidebar"] if collapsed else []) + ["File reading subagent task"]
        )


@pytest.mark.parametrize("prompt", ["/smart-router logs", "Read the follow-up file"])
def test_followup_does_not_type_when_desktop_returns_home_during_composer_readiness(
    harness, tasks, monkeypatch, prompt
):
    snapshots = 0
    delivered = []
    now = [0]

    def native_ui(args, **kwargs):
        nonlocal snapshots
        if Path(args[0]).name == "desktop-ui" and args[1] == "snapshot":
            snapshots += 1
            page = "Invoice - Claude" if snapshots == 1 else "New task - Claude"
            return subprocess.CompletedProcess(
                args,
                0,
                stdout=json.dumps(
                    [
                        ["AXWebArea", page, "", "", "", "1", "0"],
                        ["AXTextArea", "", "Write your prompt to Claude", "", "", "1", "0"],
                    ]
                ),
            )
        delivered.append(args)
        return subprocess.CompletedProcess(args, 0, stdout="123", stderr="")

    def advance(seconds):
        now[0] += seconds

    # Desktop restarts at the OS snapshot boundary while the real composer wait runs.
    monkeypatch.setattr(tasks, "process", SimpleNamespace(run=native_ui))
    monkeypatch.setattr(harness.probe, "process", SimpleNamespace(run=native_ui))
    monkeypatch.setattr(
        harness.probe, "time", SimpleNamespace(monotonic=lambda: now[0], sleep=advance)
    )
    with pytest.raises(RuntimeError, match="Timed out waiting"):
        tasks.type_followup(harness.probe, prompt, task_page="Invoice - Claude")
    assert not delivered


@pytest.mark.parametrize("page", ["New task - Claude", "Existing task - Claude"])
def test_initial_cowork_input_requires_the_new_task_web_area(harness, tasks, monkeypatch, page):
    snapshot = json.dumps(
        [
            ["AXWindow", "New task - Claude", "", "", "", "1", "0"],
            ["AXWebArea", page, "", "", "", "1", "0"],
            ["AXTextArea", "", "Write your prompt to Claude", "", "", "1", "0"],
            ["AXButton", "", "Start task", "", "", "0", "0"],
        ]
    )
    delivered = []
    now = [0]

    def native_ui(args, **kwargs):
        if args[1] == "snapshot":
            return subprocess.CompletedProcess(args, 0, stdout=snapshot)
        assert args[1:] == ["type", "Write your prompt to Claude", "Read the task file"]
        delivered.append(args[-1])
        return subprocess.CompletedProcess(args, 0, stdout="typed")

    def advance(seconds):
        now[0] += seconds

    # Run real task orchestration and readiness; only macOS AX transport is external.
    monkeypatch.setattr(harness.probe, "process", SimpleNamespace(run=native_ui))
    monkeypatch.setattr(
        harness.probe, "time", SimpleNamespace(monotonic=lambda: now[0], sleep=advance)
    )
    if page == "New task - Claude":
        with pytest.raises(RuntimeError, match="deadline expired before submission"):
            tasks.run_task(
                harness.probe,
                {"capability": "skill", "prompt": "Read the task file"},
                {},
                deadline=0,
            )
        assert delivered == ["Read the task file"]
    else:
        with pytest.raises(RuntimeError, match="Timed out waiting for New task - Claude"):
            tasks.run_task(
                harness.probe,
                {"capability": "skill", "prompt": "Read the task file"},
                {},
                deadline=0,
            )
        assert not delivered


def test_open_task_page_reuses_the_matching_snapshot(tasks):
    snapshot = json.dumps([["AXWebArea", "Invoice - Claude", "", "", "", "1", "0"]])
    snapshots = iter([snapshot])
    desktop = SimpleNamespace(wait_for=lambda *args, **kwargs: next(snapshots))
    assert tasks.open_task_page(desktop, "Invoice - Claude") == snapshot


@pytest.mark.parametrize("prompt", ["/smart-router logs", "Follow-up task"])
def test_followup_timing_separates_navigation_readiness_focus_and_input(
    harness, tasks, monkeypatch, prompt
):
    now = [0.0]
    page = "Invoice - Claude"
    snapshot = json.dumps(
        [
            ["AXWebArea", page, "", "", "", "1", "0"],
            ["AXTextArea", "", "Write your prompt to Claude", "", "", "1", "0"],
        ]
    )

    def native_process(args, **kwargs):
        # Only native macOS transport is external; orchestration and timing remain real.
        operation = Path(args[0]).name
        # Distinct native-operation delays expose misplaced boundaries without fixing call counts.
        now[0] += (
            2
            if operation == "desktop-ui" and args[1] == "snapshot"
            else 5
            if operation == "desktop-pointer"
            else 7
            if operation == "osascript"
            else 0
        )
        output = snapshot if Path(args[0]).name == "desktop-ui" and args[1] == "snapshot" else "123"
        return subprocess.CompletedProcess(args, 0, stdout=output, stderr="")

    monkeypatch.setattr(tasks, "process", SimpleNamespace(run=native_process))
    monkeypatch.setattr(harness.probe, "process", SimpleNamespace(run=native_process))
    monkeypatch.setattr(tasks, "time", SimpleNamespace(monotonic=lambda: now[0]))
    with tasks.phase_timing(harness.probe, "logs", "routing") as record:
        tasks.type_followup(harness.probe, prompt, task_page=page, record=record)
    events = [
        json.loads(line)
        for line in (harness.probe.EVIDENCE / "phase-timing.jsonl").read_text().splitlines()
    ]
    elapsed = {event["boundary"]: event["elapsed_seconds"] for event in events}
    boundaries = [
        "navigation-start",
        "navigation-ready",
        "readiness-start",
        "composer-ready",
        "composer-focused",
        "input-start",
        "input-entered",
    ]
    timings = [elapsed[boundary] for boundary in boundaries]
    assert timings == sorted(timings)
    assert all(value >= 0 for value in timings)
    for start, end, minimum in [
        ("navigation-start", "navigation-ready", 2),
        ("readiness-start", "composer-ready", 2),
        ("composer-ready", "composer-focused", 5),
        ("input-start", "input-entered", 7),
    ]:
        assert elapsed[end] - elapsed[start] >= minimum
    assert prompt not in (harness.probe.EVIDENCE / "phase-timing.jsonl").read_text()


@pytest.mark.parametrize("action", ["off", "on", "logs", "logs --id abcd1234"])
@pytest.mark.parametrize("lost_window", ["initial", "visibility-poll"])
def test_completed_command_recovers_vm_restart_without_resubmitting(
    harness, tasks, monkeypatch, action, lost_window
):
    _exercise_command_window_restart(harness, tasks, monkeypatch, action, lost_window)


@pytest.mark.parametrize(
    "defect",
    ["no-restart", "wrong-output", "inference", "other-error", "second-loss", "wrong-page"],
)
def test_command_restart_recovery_preserves_failure_checks(harness, tasks, monkeypatch, defect):
    _exercise_command_window_restart(harness, tasks, monkeypatch, "logs", "initial", defect)


def _exercise_command_window_restart(harness, tasks, monkeypatch, action, lost_window, defect=None):
    transcript = harness.root / "session.jsonl"
    transcript.write_text("")
    page = "Invoice - Claude"
    output = "native command complete"
    completed = [
        {
            "type": "system",
            "subtype": "local_command",
            "commandRun": {
                "command": "ug:smart-router",
                "args": action,
            },
            "content": f"<local-command-stdout>{output}</local-command-stdout>",
        }
    ]
    if defect == "inference":
        completed.append({"message": {"model": "real-model"}})
    state = {"submitted": False, "restarts": 0, "reads": 0}
    sends = []
    recoveries = []
    visible = json.dumps(
        [
            ["AXWebArea", page, "", "", "", "1", "0"],
            ["AXStaticText", output, "", "", "", "1", "0"],
        ]
    )

    def send(*args, **kwargs):
        sends.append(action)
        state.update(submitted=True, restarts=0 if defect == "no-restart" else 1)

    def snapshot(*args, **kwargs):
        if not state["submitted"]:
            return "[]"
        state["reads"] += 1
        if lost_window == "visibility-poll" and state["reads"] == 1:
            return "[]"
        raise RuntimeError(
            "Unrelated AX error" if defect == "other-error" else "Claude window is unavailable"
        )

    def wait_for(labels, **kwargs):
        recoveries.append(labels)
        if defect == "wrong-page":
            raise RuntimeError("Timed out waiting for original page")
        return (
            json.dumps([["AXWebArea", page, "", "", "", "1", "0"]])
            if defect == "second-loss"
            else visible
        )

    # Native input/AX transport is external; receipt validation and recovery stay real.
    monkeypatch.setattr(tasks, "type_followup", lambda *args, **kwargs: None)
    monkeypatch.setattr(tasks, "pointer_click", send)
    monkeypatch.setitem(
        tasks.session_evidence, "read_records", lambda _: completed if state["submitted"] else []
    )
    monkeypatch.setattr(tasks.time, "sleep", lambda _: None)
    desktop = SimpleNamespace(
        ui=snapshot,
        wait_for=wait_for,
        vm_restarts=lambda: state["restarts"],
        save=harness.probe.save,
    )
    if defect:
        with pytest.raises(RuntimeError):
            tasks.run_session_command(
                desktop,
                transcript,
                action,
                ["wrong" if defect == "wrong-output" else output],
                task_page=page,
            )
    else:
        tasks.run_session_command(desktop, transcript, action, [output], task_page=page)
        assert json.loads((harness.probe.EVIDENCE / "command-ui.json").read_text()) == json.loads(
            visible
        )
    assert sends == [action]
    if defect in {"no-restart", "wrong-output", "inference", "other-error"}:
        assert not recoveries
    else:
        assert recoveries and all(page in labels for labels in recoveries)
        assert len(recoveries) <= 2


def test_combined_routing_preparation_failure_has_phase_local_evidence(harness, tasks, monkeypatch):
    evidence = harness.probe.EVIDENCE
    (evidence / "configuration.json").write_text(
        '{"label":"Haiku","model":"system.ai.claude-haiku-4-5"}'
    )
    monkeypatch.setitem(sys.modules, "tasks", tasks)

    def prepare(_capability, desktop):
        desktop.save("routing-configure.txt", "configuration evidence")
        raise RuntimeError("routing configuration failed")

    monkeypatch.setattr(tasks, "prepare_task", prepare)
    assert harness.probe.run_skill_routing_task(harness.root) == 1
    assert (evidence / "routing-on/routing-configure.txt").read_text() == "configuration evidence"
    assert not (evidence / "routing-configure.txt").exists()
    for capability in ("skill", "routing-on"):
        report = json.loads((evidence / capability / "result.json").read_text())
        assert report["passed"] is False
        assert report["submitted"] is False
        assert report["failurePhase"] == "setup"
    assert harness.probe.EVIDENCE == evidence
