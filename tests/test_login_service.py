"""ug's per-user login services: install, restart and removal on each OS."""

from __future__ import annotations

import os
import plistlib
from subprocess import CalledProcessError
from unittest.mock import Mock

import pytest

from ucode import login_service, managed_files

_SERVICE_PATH = login_service.service_path
_RUN = login_service._run
SERVICE = login_service.LoginService(label="com.databricks.ug-test", unit="ug-test.service")
ARGV = ["/opt/ug/bin/ug", "copilot-app-relay"]


@pytest.fixture(autouse=True)
def _env(tmp_path, monkeypatch):
    monkeypatch.setattr(login_service, "service_path", _SERVICE_PATH)
    monkeypatch.setattr(login_service, "_run", _RUN)
    monkeypatch.setattr(login_service.Path, "home", lambda: tmp_path)
    monkeypatch.delenv("XDG_CONFIG_HOME", raising=False)
    monkeypatch.setenv("PATH", "/usr/bin")
    for name in login_service.SERVICE_ENV:
        monkeypatch.setenv(name, "unset")
        monkeypatch.delenv(name)


def _os(monkeypatch, value):
    monkeypatch.setattr(login_service, "current_os", lambda: value)


def test_systemd_unit_lifecycle(tmp_path, monkeypatch):
    _os(monkeypatch, managed_files.OS.LINUX)
    commands = []
    monkeypatch.setattr(
        login_service.subprocess_cross_os,
        "run",
        Mock(side_effect=lambda argv, **_: commands.append(argv[2:])),
    )
    path = tmp_path / ".config" / "systemd" / "user" / "ug-test.service"

    login_service.ensure(SERVICE, ARGV)
    text = path.read_text()
    assert text.startswith(login_service.MARKER)
    assert "StartLimitIntervalSec=0" in text
    if os.name != "nt":
        assert path.stat().st_mode & 0o777 == 0o600
    assert 'ExecStart="/opt/ug/bin/ug" "copilot-app-relay"' in text
    assert "Restart=always" in text
    assert 'Environment="PATH=/usr/bin"' in text
    assert "WantedBy=default.target" in text
    login_service.ensure(SERVICE, ARGV)
    login_service.ensure(SERVICE, ARGV, restart=True)
    assert login_service.installed(SERVICE)
    assert login_service.remove(SERVICE)
    assert not path.exists()
    assert not login_service.remove(SERVICE)
    assert commands == [
        ["daemon-reload"],
        ["enable", "ug-test.service"],
        ["restart", "ug-test.service"],
        # Unchanged: start a stopped one without restarting a running one.
        ["enable", "ug-test.service"],
        ["start", "ug-test.service"],
        ["enable", "ug-test.service"],
        ["restart", "ug-test.service"],
        ["disable", "--now", "ug-test.service"],
        ["daemon-reload"],
    ]


def test_launch_agent_lifecycle(tmp_path, monkeypatch):
    _os(monkeypatch, managed_files.OS.MACOS)
    monkeypatch.setattr(login_service.os, "getuid", lambda: 501, raising=False)
    target = "gui/501/com.databricks.ug-test"
    loaded = False
    commands = []

    def launchctl(argv, **_kwargs):
        nonlocal loaded
        commands.append(argv[1:])
        if argv[1] == "bootstrap":
            loaded = True
        elif argv[1] == "bootout":
            loaded = False
        elif not loaded:
            raise CalledProcessError(113, argv, stderr="Could not find service")

    monkeypatch.setattr(login_service.subprocess_cross_os, "run", Mock(side_effect=launchctl))
    path = tmp_path / "Library" / "LaunchAgents" / "com.databricks.ug-test.plist"

    login_service.ensure(SERVICE, ARGV)
    assert plistlib.loads(path.read_bytes()) == {
        "Label": "com.databricks.ug-test",
        "ProgramArguments": ARGV,
        "EnvironmentVariables": {"PATH": "/usr/bin"},
        "RunAtLoad": True,
        "KeepAlive": True,
    }
    login_service.ensure(SERVICE, ARGV)
    login_service.ensure(SERVICE, ARGV, restart=True)
    assert login_service.remove(SERVICE)
    assert not path.exists()
    assert commands == [
        ["print", target],
        ["bootstrap", "gui/501", str(path)],
        ["print", target],
        ["print", target],
        ["bootout", target],
        ["print", target],
        ["bootstrap", "gui/501", str(path)],
        ["bootout", target],
    ]


def test_scheduled_task_lifecycle(tmp_path, monkeypatch):
    _os(monkeypatch, managed_files.OS.WINDOWS)
    monkeypatch.setenv("USERDOMAIN", "CORP")
    monkeypatch.setenv("USERNAME", "dev")
    registered = running = False
    verbs = []

    def schtasks(argv, **_kwargs):
        nonlocal registered, running
        verb = argv[1]
        verbs.append(verb)
        assert argv[2:4] == ["/TN", "com.databricks.ug-test"]
        if verb == "/Create":
            registered = True
        elif verb == "/Delete":
            registered = running = False
        elif not registered or (verb == "/End" and not running):
            raise CalledProcessError(1, argv, stderr="ERROR:")
        elif verb in ("/Run", "/End"):
            running = verb == "/Run"

    monkeypatch.setattr(login_service.subprocess_cross_os, "run", Mock(side_effect=schtasks))
    path = tmp_path / ".ucode" / "com.databricks.ug-test.xml"

    login_service.ensure(SERVICE, ["C:\\py\\pythonw.exe", "-m", "ucode.cli", "copilot-app-relay"])
    assert path.read_bytes().startswith((b"\xff\xfe", b"\xfe\xff"))
    task = path.read_text(encoding="utf-16")
    assert "<Command>C:\\py\\pythonw.exe</Command>" in task
    assert "<Arguments>-m ucode.cli copilot-app-relay</Arguments>" in task
    assert "<UserId>CORP\\dev</UserId>" in task
    argv = ["C:\\py\\pythonw.exe", "-m", "ucode.cli", "copilot-app-relay"]
    login_service.ensure(SERVICE, argv)
    login_service.ensure(SERVICE, argv, restart=True)
    assert login_service.remove(SERVICE)
    assert not registered and not path.exists()
    assert verbs == [
        *["/End", "/Create", "/Run"],
        *["/Query", "/Run"],
        *["/Query", "/End", "/Run"],
        *["/End", "/Delete"],
    ]


def test_carries_proxy_and_tls_settings(monkeypatch):
    monkeypatch.setenv("HTTPS_PROXY", "http://proxy.example.com:8080")
    monkeypatch.setenv("no_proxy", ".example.com")
    monkeypatch.setenv("SSL_CERT_FILE", "/etc/corp/ca.pem")
    env = login_service.service_env()
    assert env["HTTPS_PROXY"] == "http://proxy.example.com:8080"
    assert env["no_proxy"] == ".example.com"
    assert env["SSL_CERT_FILE"] == "/etc/corp/ca.pem"


def test_never_replaces_or_removes_a_service_file_ug_did_not_write(tmp_path, monkeypatch):
    _os(monkeypatch, managed_files.OS.LINUX)
    run = Mock()
    monkeypatch.setattr(login_service.subprocess_cross_os, "run", run)
    path = login_service.service_path(SERVICE)
    path.parent.mkdir(parents=True)
    path.write_text("[Service]\nExecStart=/bin/true\n")
    with pytest.raises(RuntimeError, match="unmanaged"):
        login_service.ensure(SERVICE, ARGV)
    assert not login_service.remove(SERVICE)
    assert path.read_text() == "[Service]\nExecStart=/bin/true\n"
    run.assert_not_called()


def test_systemd_escapes_arguments():
    text = login_service._unit_text(["/opt/u g/ug", "--x", "100%$HOME"], {})
    assert 'ExecStart="/opt/u g/ug" "--x" "100%%$$HOME"' in text
