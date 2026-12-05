"""``ug configure``'s GitHub Copilot desktop app setup: ug's plugin, and ug's providers in a running
app, against a fake of the app's WebSocket API."""

from __future__ import annotations

import json
import os
import re
from pathlib import Path
from unittest.mock import Mock

import pytest

from tests.test_copilot_app import CATALOG, FakeApp, seed
from ucode import agents as agents_mod
from ucode import state
from ucode.agents.desktop import copilot_app
from ucode.agents.desktop import copilot_app_plugin as plugin
from ucode.agents.desktop import setup as desktop_setup
from ucode.agents.vscode import copilot_models as real_copilot_models
from ucode.workspace import SELECTOR_HEADER_NAMES, selector_headers

WS = "https://example.cloud.databricks.com"
STATE = {"workspace": WS, "profile": "dev"}


@pytest.fixture(autouse=True)
def _app_home(tmp_path, monkeypatch):
    """The app's settings and ug's plugin live under ``tmp_path``; the conftest already keeps
    every test away from a real app, and nothing here can start one."""
    monkeypatch.setattr(desktop_setup, "copilot_app_installed", lambda: True)
    monkeypatch.setattr("ucode.agents.vscode.copilot_models", lambda *args, **kwargs: CATALOG)
    monkeypatch.setattr("ucode.agents.copilot.uses_seat_relay", lambda *args, **kwargs: False)
    monkeypatch.setattr("ucode.agents.copilot.agent_version", lambda binary: "1.0.91")
    ug = tmp_path / "opt" / "ug" / "bin" / ("ug.exe" if os.name == "nt" else "ug")
    ug.parent.mkdir(parents=True)
    ug.write_text("")
    monkeypatch.setattr("ucode.databricks.ug_binary", lambda: str(ug))
    monkeypatch.setattr(
        "ucode.databricks.databricks_cli_path", lambda: "/opt/databricks/bin/databricks"
    )
    monkeypatch.setattr(plugin, "UNLOAD_WAIT_S", 0)
    popen = Mock()
    monkeypatch.setattr("ucode.os_compatibility.subprocess_cross_os.popen", popen)
    yield
    popen.assert_not_called()


@pytest.fixture
def app(tmp_path):
    fake = FakeApp(tmp_path / ".copilot")
    yield fake
    fake.stop()


def _settings_path() -> Path:
    return plugin.copilot_settings_path()


def _settings() -> dict:
    return json.loads(_settings_path().read_text())


def _extension_config() -> dict:
    path = plugin.plugin_root() / "plugins" / plugin.PLUGIN / "extensions" / plugin.EXTENSION
    return json.loads((path / "config.json").read_text())


def _out(capsys) -> str:
    return " ".join(capsys.readouterr().out.split())


def _register(fake, app_state=STATE, **kwargs):
    seed(fake, copilot_app.state_providers(app_state, **kwargs).app)


class TestConfigure:
    def test_installs_the_plugin_with_the_app_rows(self, capsys):
        desktop_setup.configure_copilot_app(STATE, provider=None, location=None)

        assert plugin.status() == "installed"
        assert _settings()["enabledPlugins"] == {plugin.PLUGIN_KEY: True}
        config = _extension_config()
        desired = copilot_app.state_providers(STATE)
        assert [p["name"] for p in config["providers"]] == [p.id for p in desired.app]
        assert [rows["provider"]["id"] for rows in config["app"]["providers"]] == [
            p.id for p in desired.app
        ]
        assert config["app"]["ownedProviderIds"] == list(copilot_app.OWNED_PROVIDER_IDS)
        assert config["databricksPath"] == "/opt/databricks/bin/databricks"
        assert Path(config["tokenCommand"][0]).parent.as_posix().endswith("/opt/ug/bin")
        assert config["tokenCommand"][1] == "auth-token"
        assert "/opt/databricks/bin" in config["pathDirs"]
        out = _out(capsys)
        assert (
            "In the GitHub Copilot app: open it (or restart it), then open the model picker" in out
        )
        assert "Settings -> Model providers" not in out

    def test_never_talks_to_the_running_app(self, app):
        desktop_setup.configure_copilot_app(STATE, provider=None, location=None)

        assert app.received == []

    def test_the_plugin_selects_the_saved_workspace_on_a_shared_host(self):
        desktop_setup.configure_copilot_app(
            {**STATE, "workspace_id": "1234567890"}, provider=None, location=None
        )

        for provider in _extension_config()["providers"]:
            selected = {
                name: provider["headers"][name]
                for name in SELECTOR_HEADER_NAMES
                if name in provider["headers"]
            }
            assert selected == selector_headers("1234567890")

    def test_records_the_databricks_cli_for_helpers_without_it_on_path(self):
        desktop_setup.configure_copilot_app(STATE, provider=None, location=None)

        assert state.recorded_databricks_cli() == "/opt/databricks/bin/databricks"

    @pytest.mark.parametrize("content", ["{", "[]"])
    def test_unreadable_settings_are_left_alone(self, content, capsys):
        _settings_path().parent.mkdir(parents=True)
        _settings_path().write_text(content)

        desktop_setup.configure_copilot_app(STATE, provider=None, location=None)

        assert _settings_path().read_text() == content
        assert not plugin.plugin_root().exists()
        assert "Skipped the GitHub Copilot app" in _out(capsys)

    def test_warns_about_telemetry_keys_that_disable_the_plugin(self, capsys):
        _settings_path().parent.mkdir(parents=True)
        _settings_path().write_text(json.dumps({"telemetry": {"filePath": "/tmp/spans"}}))

        desktop_setup.configure_copilot_app(STATE, provider=None, location=None)

        assert plugin.status() == "installed"
        out = _out(capsys)
        assert "ignores its whole settings file" in out
        assert "telemetry.filePath" in out


class TestManagedDefaultModel:
    def _name(self, model_id):
        rows = [row for p in copilot_app.state_providers(STATE).app for row in p.models]
        return next(row["displayName"] for row in rows if row["wireModel"] == model_id)

    def test_a_managed_default_in_the_app_gets_a_hint_only(self, capsys):
        app_state = {**STATE, "copilot_default_model": "gpt-5-2"}

        desktop_setup.configure_copilot_app(app_state, provider=None, location=None)

        name = self._name("system.ai.gpt-5-2")
        assert (
            f"To start new chats on {name}, pick it in the GitHub Copilot app; Settings -> "
            "Sessions -> Default model makes it stick."
        ) in _out(capsys)
        assert "defaultModel" not in json.dumps(_extension_config())
        assert "defaultModel" not in _settings_path().read_text()

    def test_no_hint_without_a_managed_default_the_app_has(self, capsys):
        app_state = {**STATE, "copilot_default_model": "kimi-k3"}

        desktop_setup.configure_copilot_app(app_state, provider=None, location=None)
        desktop_setup.configure_copilot_app(STATE, provider=None, location=None)

        assert "To start new chats on" not in _out(capsys)


class TestSeatRelayProvider:
    WARNING = (
        "The GitHub Copilot app isn't set up to route its GitHub Copilot models through "
        "copilot-seats. Run `ug configure --agents copilot` again."
    )

    @pytest.fixture(autouse=True)
    def _relay(self, monkeypatch):
        self.checked = []

        def uses_seat_relay(state, provider, *, tool):
            self.checked.append((provider, tool))
            return provider == "copilot-seats"

        monkeypatch.setattr("ucode.agents.copilot.uses_seat_relay", uses_seat_relay)

    def test_configure_routes_the_apps_own_models_through_the_relay(self, capsys):
        desktop_setup.configure_copilot_app(STATE, provider="copilot-seats", location=None)

        assert plugin.status() == "installed"
        config = _extension_config()
        assert config["providers"] == []
        assert config["models"] == []
        assert config["app"]["providers"] == []
        relay = config["seatRelay"]
        assert relay["gatewayBase"] == WS
        assert relay["providerService"] == "copilot-seats"
        assert relay["askGitHub"] is True
        assert relay["headers"]["x-databricks-use-coding-agent-mode"] == "true"
        assert "User-Agent" not in relay["headers"]
        assert re.fullmatch(r"ucode/\S+ \(.*\)", relay["userAgent"])
        assert plugin.seat_relay_provider() == "copilot-seats"
        out = _out(capsys)
        assert (
            "GitHub Copilot app: installed ug's plugin, routing Copilot through copilot-seats"
            in out
        )
        assert "In the GitHub Copilot app: open it (or restart it), then start a chat" in out
        assert self.checked == [("copilot-seats", "vscode")]

    def test_another_provider_service_gets_rows_and_no_relay(self, capsys):
        desktop_setup.configure_copilot_app(STATE, provider="team-models", location=None)

        assert plugin.status() == "installed"
        assert _extension_config()["seatRelay"] is None
        assert plugin.seat_relay_provider() is None
        assert "seat" not in _out(capsys)

    def test_status_shows_the_relay(self):
        desktop_setup.configure_copilot_app(STATE, provider="copilot-seats", location=None)

        result = desktop_setup.copilot_app_status(STATE, provider="copilot-seats", location=None)

        assert result is not None
        assert result.row == "plugin installed, models through copilot-seats"
        assert result.warnings == ()

    def test_status_points_at_the_diagnostics_log_once_the_extension_wrote_one(self):
        desktop_setup.configure_copilot_app(STATE, provider="copilot-seats", location=None)
        assert (
            desktop_setup.copilot_app_status(STATE, provider="copilot-seats", location=None).notes
            == ()
        )

        log = plugin._extension_dir(plugin.plugin_root()) / "seat-relay-debug.log"
        log.write_text('{"event":"start"}\n')

        result = desktop_setup.copilot_app_status(STATE, provider="copilot-seats", location=None)

        assert result.notes == (f"Diagnostics: {log}",)
        assert result.warnings == ()

    def test_status_warns_until_the_relay_is_configured(self):
        desktop_setup.configure_copilot_app(STATE, provider="team-models", location=None)

        result = desktop_setup.copilot_app_status(STATE, provider="copilot-seats", location=None)

        assert result is not None
        assert result.row == "plugin installed, models not through the seat relay"
        assert result.warnings == (self.WARNING,)


class TestConfigureCopilotApp:
    def test_sets_up_the_installed_app(self):
        agents_mod.configure_copilot_app(STATE, provider=None, parent_schema=None)

        assert plugin.status() == "installed"


class TestCopilotAppLocation:
    """The real detection, which the conftest otherwise stubs out for every test."""

    @pytest.fixture(autouse=True)
    def _nowhere(self, tmp_path, monkeypatch):
        from ucode.managed_files import OS

        monkeypatch.setattr(desktop_setup, "current_os", lambda: OS.LINUX)
        monkeypatch.setattr(desktop_setup, "_COPILOT_APP_LINUX_BINARIES", (tmp_path / "github",))
        monkeypatch.setattr(
            desktop_setup, "_linux_desktop_entry_dirs", lambda: (tmp_path / "applications",)
        )
        monkeypatch.setattr(desktop_setup, "_linux_appimage_dirs", lambda: (tmp_path / "images",))
        monkeypatch.setattr(copilot_app, "process_running", lambda pid: False)

    def _run_files(self, pid: int) -> None:
        run = copilot_app.copilot_home() / "run"
        run.mkdir(parents=True)
        (run / "ws.port").write_text(f"4321\n{pid}\n")

    def test_nothing_found(self):
        assert desktop_setup.copilot_app_location() is None

    def test_the_binary(self, tmp_path):
        (tmp_path / "github").write_text("")

        assert desktop_setup.copilot_app_location() == tmp_path / "github"

    def test_run_files_of_a_closed_app_do_not_count(self):
        self._run_files(4242)

        assert desktop_setup.copilot_app_location() is None

    @pytest.mark.parametrize(
        ("name", "text"),
        [
            (
                "com.github.githubapp.desktop",
                "[Desktop Entry]\nName=GitHub\nExec=/usr/bin/github\n",
            ),
            (
                "GitHub Copilot.desktop",
                "[Desktop Entry]\nName=GitHub Copilot\nExec=env K=V github %u\n",
            ),
            (
                "copilot.desktop",
                '[Desktop Entry]\nName=GitHub Copilot (work)\nExec="/opt/apps/github" %u\n',
            ),
        ],
        ids=["the-apps-own-entry", "a-launcher-entry", "a-quoted-path"],
    )
    def test_a_desktop_entry(self, tmp_path, name, text):
        (tmp_path / "applications").mkdir()
        (tmp_path / "applications" / name).write_text(text)

        assert desktop_setup.copilot_app_location() == tmp_path / "applications" / name

    @pytest.mark.parametrize(
        "text",
        [
            "[Desktop Entry]\nName=GitHub Desktop\nExec=github-desktop %u\n",
            "[Desktop Entry]\nName=GitHub Copilot notes\nExec=gedit copilot.md\n",
            "[Desktop Entry]\nName=Copilot\nExec=/usr/bin/github\n",
        ],
        ids=["another-github-app", "the-name-alone", "the-command-alone"],
    )
    def test_other_desktop_entries_do_not_count(self, tmp_path, text):
        (tmp_path / "applications").mkdir()
        (tmp_path / "applications" / "other.desktop").write_text(text)

        assert desktop_setup.copilot_app_location() is None

    def test_an_appimage(self, tmp_path):
        (tmp_path / "images").mkdir()
        (tmp_path / "images" / "GitHub-Copilot-1.4.3.AppImage").write_text("")
        (tmp_path / "images" / "Other.AppImage").write_text("")

        assert (
            desktop_setup.copilot_app_location()
            == tmp_path / "images" / "GitHub-Copilot-1.4.3.AppImage"
        )


class TestWindowsUgExe:
    EXE = r"C:\uv\bin\ug.exe"

    def _windows(self, monkeypatch, found, launcher):
        monkeypatch.setattr(desktop_setup, "current_os", lambda: desktop_setup.OS.WINDOWS)
        monkeypatch.setattr("ucode.databricks.ug_binary", lambda: found)
        monkeypatch.setattr("ucode.databricks.running_launcher", lambda: launcher)


class TestRemove:
    def test_unregisters_the_running_app_and_removes_the_plugin(self, app):
        desktop_setup.configure_copilot_app(STATE, provider=None, location=None)
        _register(app)

        assert desktop_setup.revert_copilot_app() == "removed"
        assert app.providers == {}
        assert plugin.status() == "not_installed"
        assert not _settings_path().exists()

    def test_a_closed_app_leaves_the_removal_to_the_plugins_next_start(self):
        desktop_setup.configure_copilot_app(STATE, provider=None, location=None)

        result = desktop_setup.revert_copilot_app()

        assert result == desktop_setup.COPILOT_APP_REMOVAL_PENDING
        assert "the next time the GitHub Copilot app starts" in result
        assert plugin.status() == "removal_pending"
        assert _settings()["enabledPlugins"] == {plugin.PLUGIN_KEY: True}
        assert _extension_config()["remove"] is True

    def test_a_later_run_deletes_what_the_plugin_left_behind(self):
        desktop_setup.configure_copilot_app(STATE, provider=None, location=None)
        desktop_setup.revert_copilot_app()
        _settings_path().write_text(json.dumps({"model": "kept"}))

        result = desktop_setup.copilot_app_status(STATE, provider=None, location=None)

        assert result is not None
        assert result.row == "plugin not installed, models unknown (app closed)"
        assert not plugin.plugin_root().exists()
        assert _settings() == {"model": "kept"}

    def test_a_pending_removal_is_kept_while_its_keys_remain(self):
        desktop_setup.configure_copilot_app(STATE, provider=None, location=None)
        desktop_setup.revert_copilot_app()

        result = desktop_setup.copilot_app_status(STATE, provider=None, location=None)

        assert result is not None
        assert result.row == desktop_setup.COPILOT_APP_REMOVAL_PENDING
        assert plugin.plugin_root().exists()

    def test_status_after_revert_shows_the_pending_removal_then_cleans_up(self):
        desktop_setup.configure_copilot_app(STATE, provider=None, location=None)
        desktop_setup.revert_copilot_app()

        assert desktop_setup.copilot_app_unconfigured_status() == (
            desktop_setup.COPILOT_APP_REMOVAL_PENDING
        )
        _settings_path().write_text("{}")

        assert desktop_setup.copilot_app_unconfigured_status() is None
        assert not plugin.plugin_root().exists()
        assert not _settings_path().exists()

    def test_reverting_with_the_app_open_after_a_pending_removal_finishes_it(self, app):
        desktop_setup.configure_copilot_app(STATE, provider=None, location=None)
        desktop_setup.revert_copilot_app()
        _register(app)

        assert desktop_setup.revert_copilot_app() == "removed"
        assert app.providers == {}
        assert not plugin.plugin_root().exists()
        assert not _settings_path().exists()

    def test_configure_again_cancels_a_pending_removal(self):
        desktop_setup.configure_copilot_app(STATE, provider=None, location=None)
        desktop_setup.revert_copilot_app()

        desktop_setup.configure_copilot_app(STATE, provider=None, location=None)

        assert plugin.status() == "installed"
        assert "remove" not in _extension_config()

    def test_a_second_revert_after_opening_the_app_removes_the_rows(self, app):
        _register(app)

        assert desktop_setup.revert_copilot_app() == "removed"
        assert app.providers == {}

    def test_nothing_set_up(self):
        assert desktop_setup.revert_copilot_app() == "not set up"


class TestStatus:
    def _status(self, app_state=STATE):
        return desktop_setup.copilot_app_status(app_state, provider=None, location=None)

    def test_a_moved_ug_warns(self, app):
        desktop_setup.configure_copilot_app(STATE, provider=None, location=None)
        _register(app)
        Path(_extension_config()["ugPath"]).unlink()

        result = self._status()

        assert result.row == "plugin installed, models registered"
        assert len(result.warnings) == 1
        assert "which no longer exists" in result.warnings[0]
        assert "`ug configure --agents copilot`" in result.warnings[0]

    def test_installed_and_registered(self, app):
        desktop_setup.configure_copilot_app(STATE, provider=None, location=None)
        _register(app)

        result = self._status()

        assert result is not None
        assert result.row == "plugin installed, models registered"
        assert result.warnings == ()

    def test_registered_rows_without_the_plugin_fail(self, app):
        _register(app)

        result = self._status()

        assert result is not None
        assert result.row == "plugin not installed, models registered"
        assert "their turns fail without it" in result.warnings[0]

    def test_a_disabled_plugin(self, app):
        desktop_setup.configure_copilot_app(STATE, provider=None, location=None)
        _register(app)
        settings = _settings()
        settings["enabledPlugins"][plugin.PLUGIN_KEY] = False
        _settings_path().write_text(json.dumps(settings))

        result = self._status()

        assert result is not None
        assert result.row == "plugin disabled, models registered"
        assert "is turned off" in result.warnings[0]

    def test_invalid_settings(self, app):
        desktop_setup.configure_copilot_app(STATE, provider=None, location=None)
        _register(app)
        _settings_path().write_text("{")

        result = self._status()

        assert result is not None
        assert result.row == "plugin invalid settings, models registered"
        assert "isn't valid JSON" in result.warnings[0]

    def test_telemetry_keys_are_reported(self):
        desktop_setup.configure_copilot_app(STATE, provider=None, location=None)
        settings = _settings()
        settings["telemetry"] = {"enabled": True, "endpoint": "http://localhost:4318"}
        _settings_path().write_text(json.dumps(settings))

        result = self._status()

        assert result is not None
        assert result.row == "plugin installed, ignored, models unknown (app closed)"
        assert "telemetry.enabled, telemetry.endpoint" in result.warnings[0]
        assert "managed settings" in result.warnings[0]

    def test_another_workspace_is_out_of_date(self, app):
        desktop_setup.configure_copilot_app(STATE, provider=None, location=None)
        _register(app, {**STATE, "workspace": "https://other.cloud.databricks.com"})

        result = self._status()

        assert result is not None
        assert result.row == "plugin installed, models out of date"
        assert "don't match" in result.warnings[0]


def test_ignored_settings_reason_names_only_rejected_telemetry_keys(tmp_path):
    path = tmp_path / "settings.json"
    path.write_text(json.dumps({"telemetry": {"exporter": "x"}, "model": "y"}))
    assert desktop_setup.copilot_settings_ignored_reason(path) is None
    path.write_text(json.dumps({"telemetry": {"protocol": "http", "resourceAttributes": {}}}))
    reason = desktop_setup.copilot_settings_ignored_reason(path)
    assert reason is not None
    assert "telemetry.protocol, telemetry.resourceAttributes" in reason


def test_a_missing_catalog_names_the_app():
    with pytest.raises(RuntimeError, match="models for the GitHub Copilot app"):
        real_copilot_models({"workspace": WS}, agent="the GitHub Copilot app")


class TestEarlierBuildsTracing:
    """What an earlier build wrote for the app's own trace export goes on configure and revert."""

    BLOCK = (
        "# >>> unity-gateway: GitHub Copilot app >>>\n"
        'if [ -n "${COPILOT_RESOLVING_ENVIRONMENT:-}" ]; then\n'
        "  export COPILOT_OTEL_ENABLED=true\n"
        "fi\n"
        "# <<< unity-gateway: GitHub Copilot app <<<\n"
    )
    PROVIDER = {"path": "/opt/ug/bin/ug", "args": ["otel-headers", "--host", WS]}

    @pytest.fixture
    def home(self, tmp_path):
        home = tmp_path / "home"
        home.mkdir()
        return home

    def _record(self, payload: dict) -> Path:
        from ucode.agents.desktop import copilot_app_tracing

        path = copilot_app_tracing._record_path()
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(payload))
        return path

    def _leave_old_setup(self, home: Path) -> tuple[Path, Path, Path]:
        zshenv = home / ".zshenv"
        zshenv.write_text("export A=1\n\n" + self.BLOCK)
        custom = home / "zdot" / ".zshenv"
        custom.parent.mkdir()
        custom.write_text(self.BLOCK)
        record = self._record({"profiles": [str(custom)], "created": [str(custom)]})
        _settings_path().parent.mkdir(parents=True, exist_ok=True)
        _settings_path().write_text(
            json.dumps({"telemetry": {"headersProvider": self.PROVIDER}, "theme": "dark"})
        )
        return zshenv, custom, record

    def test_configure_removes_it(self, home):
        zshenv, custom, record = self._leave_old_setup(home)

        desktop_setup.configure_copilot_app(STATE, provider=None, location=None)

        assert zshenv.read_text() == "export A=1\n"
        assert not custom.exists()
        assert not record.exists()
        assert "telemetry" not in _settings()
        assert _settings()["theme"] == "dark"

    def test_revert_removes_it(self, home, app):
        zshenv, custom, record = self._leave_old_setup(home)

        assert desktop_setup.revert_copilot_app() == "removed"

        assert zshenv.read_text() == "export A=1\n"
        assert not custom.exists()
        assert not record.parent.exists()
        assert _settings() == {"theme": "dark"}

    @pytest.mark.parametrize(
        "args",
        [[], ["--format", "otel-headers"], ["otel-headers", "--host", WS]],
        ids=["no-args", "otel-headers-not-a-command", "ugs-arguments-another-executable"],
    )
    def test_a_users_own_headers_provider_stays(self, args):
        own = {"path": "/usr/bin/my-headers", "args": args}
        _settings_path().parent.mkdir(parents=True, exist_ok=True)
        _settings_path().write_text(json.dumps({"telemetry": {"headersProvider": own}}))

        desktop_setup.configure_copilot_app(STATE, provider=None, location=None)

        assert _settings()["telemetry"] == {"headersProvider": own}

    def test_the_saved_windows_opt_in_is_dropped(self):
        app_state = {**STATE, "copilot_app_windows_tracing": True}

        agents_mod.configure_copilot_app(app_state, provider=None, parent_schema=None)

        assert "copilot_app_windows_tracing" not in app_state
        assert plugin.status() == "installed"


@pytest.mark.parametrize(
    "flag", ["--copilot-app-windows-tracing", "--no-copilot-app-windows-tracing"]
)
def test_the_windows_tracing_flags_are_gone(flag):
    from typer.testing import CliRunner

    from ucode.cli import app

    result = CliRunner().invoke(app, ["configure", "--agents", "copilot", "--workspace", WS, flag])

    assert result.exit_code == 2
    assert "No such option" in result.output
