from __future__ import annotations

import json
import subprocess
import tomllib
from pathlib import Path

import pytest

from ucode import codex_config, custom_oauth
from ucode.agents import codex_catalog
from ucode.smart_routing import codex_interposer, v2

WS = "https://example.databricks.com"


@pytest.fixture(autouse=True)
def native_catalog(monkeypatch, tmp_path):
    prepare = codex_catalog.prepare_codex_catalog
    monkeypatch.setattr(v2, "codex_managed_config_path", lambda: tmp_path / "managed.toml")
    monkeypatch.setattr(
        codex_catalog,
        "prepare_codex_catalog",
        lambda binary, names, *, workspace, get_token, include_bundled: {
            "models": [{"slug": name, "multi_agent_version": "v2"} for name in names]
        },
    )
    return prepare


def test_plaintext_catalog_preserves_source_menu_and_other_metadata(tmp_path):
    source = tmp_path / "user.json"
    original = {
        "models": [
            {
                "slug": "gpt-6-luna",
                "multi_agent_version": "v2",
                "multi_agent_tools_in_code_mode": False,
                "future": {"x": 1},
            },
            {"slug": "glm-5-3-flash", "multi_agent_version": None},
            {"slug": "hidden-alias", "multi_agent_version": "v2", "visibility": "hide"},
        ]
    }
    source.write_text(json.dumps(original))
    before = source.read_bytes()
    output = tmp_path / "session.json"
    assert v2._codex_routing_catalog(
        "codex", str(source), [], output, workspace=WS, get_token=lambda: "token"
    ) == str(output)
    expected = json.loads(before)
    for model in expected["models"]:
        model["multi_agent_tools_in_code_mode"] = True
    assert json.loads(output.read_text()) == expected
    assert source.read_bytes() == before


def test_plaintext_catalog_rejects_unreadable_source(tmp_path):
    with pytest.raises(RuntimeError, match="Cannot load the Codex model catalog"):
        v2._codex_routing_catalog(
            "codex",
            str(tmp_path / "missing"),
            [],
            tmp_path / "out",
            workspace=WS,
            get_token=lambda: "token",
        )


@pytest.mark.parametrize("row", [None, "not-a-model"])
def test_plaintext_catalog_rejects_non_object_rows(tmp_path, row):
    source = tmp_path / "invalid.json"
    source.write_text(json.dumps({"models": [row]}), encoding="utf-8")

    with pytest.raises(RuntimeError, match="Cannot load the Codex model catalog"):
        v2._codex_routing_catalog(
            "codex", source, [], tmp_path / "out", workspace=WS, get_token=lambda: "token"
        )


def test_smart_routing_switch_message_is_boxed():
    message = v2.format_routing_notice("model-x", "Because X.")

    assert message == (
        "┌───────────────────────────────────────────────────────────────────────────┐\n"
        "│ Using Unity Gateway Smart Router.                                         │\n"
        "│ Selected Model : model-x                                                  │\n"
        "│ Reason : Because X.                                                       │\n"
        "│ Spawned subagents are routed independently based on their own complexity. │\n"
        "└───────────────────────────────────────────────────────────────────────────┘"
    )


def test_smart_routing_switch_message_wraps_to_fixed_width():
    message = v2.format_routing_notice(
        "model-x",
        "This rationale is deliberately long enough to wrap onto another line "
        "without making the routing box wider.",
    )

    lines = message.splitlines()
    assert len({len(line) for line in lines}) == 1
    assert lines[0] == "┌" + ("─" * 75) + "┐"
    assert "│ Reason : This rationale is deliberately long enough to wrap onto another  │" in lines
    assert "│ line without making the routing box wider.                                │" in lines


class TestLaunchCodex:
    def _run_app_server_launch_case(
        self,
        tmp_path,
        monkeypatch,
        native_catalog,
        *,
        source_model,
        catalog_source,
        launch_source,
        failure=None,
        rendered_overlay=False,
    ):
        launches = []
        token_calls = []
        empty_discovery = source_model is None and catalog_source is None and failure is None
        if empty_discovery:
            monkeypatch.setattr(codex_catalog, "prepare_codex_catalog", native_catalog)
            monkeypatch.setattr(
                codex_catalog,
                "_run_catalog_command",
                lambda *_args: subprocess.CompletedProcess(
                    [],
                    0,
                    json.dumps(
                        {"models": [{"slug": name} for name in ("gpt-start", "gpt-alternative")]}
                    ),
                ),
            )

        def get_token(*_args, **_kwargs):
            token_calls.append(True)
            return "token"

        monkeypatch.setattr(custom_oauth, "get_databricks_token", get_token)

        catalogs = {}
        for name in (catalog_source, launch_source):
            if name and name not in catalogs:
                path = tmp_path / f"{name}.json"
                path.write_text(
                    json.dumps({"models": [{"slug": f"{name}-model", "source": name}]}),
                    encoding="utf-8",
                )
                catalogs[name] = path
        monkeypatch.setattr(v2, "custom_catalog_path", lambda: catalogs.get(catalog_source))
        session_env_path = tmp_path / "launch" / "env.json"
        session_env_path.parent.mkdir()
        monkeypatch.setattr(v2, "_prepare_smart_router_session", lambda _agent: session_env_path)
        monkeypatch.setenv(v2.SESSION_PYTHON_ENV_VAR, "python")

        warnings = []
        monkeypatch.setattr(v2, "print_warning", warnings.append)
        builder_calls = []
        if failure == "builder":

            def fail_builder(binary, names, *, workspace, get_token, include_bundled):
                builder_calls.append((workspace, get_token()))
                raise RuntimeError("catalog builder failed")

            monkeypatch.setattr(codex_catalog, "prepare_codex_catalog", fail_builder)
        elif failure == "write":

            def fail_write(*_args, **_kwargs):
                raise OSError("catalog write failed")

            monkeypatch.setattr(v2, "write_json_file", fail_write)

        launch_catalogs = {}

        def hand_off(argv):
            launches.append(argv)
            config = tomllib.loads("\n".join(argv[1:-1][1::2]))
            if catalog := config.get("model_catalog_json"):
                launch_catalogs[catalog] = json.loads(Path(catalog).read_text())
            raise SystemExit(0)

        monkeypatch.setattr(v2, "exec_or_spawn", hand_off)
        launch_config = {"model_provider": "Databricks"}
        if source_model:
            launch_config["model"] = source_model
        if launch_source:
            launch_config["model_catalog_json"] = str(catalogs[launch_source])

        with pytest.raises(SystemExit) as exc:
            v2.launch_codex(
                {"workspace": WS},
                ["app-server"],
                binary="codex",
                start_model="gpt-start",
                render_overlay=lambda *_args, **_kw: (
                    dict(launch_config)
                    if rendered_overlay
                    else pytest.fail("rendered the default overlay")
                ),
                launch_config=None if rendered_overlay else launch_config,
                available_models=[] if empty_discovery else ["mps-primary"],
            )

        assert exc.value.code == 0
        [argv] = launches
        assert argv[-1] == "app-server"
        config = tomllib.loads("\n".join(argv[1:-1][1::2]))
        assert config.get("model") == source_model
        return {
            "builder_calls": builder_calls,
            "catalogs": catalogs,
            "config": config,
            "empty_discovery": empty_discovery,
            "output": session_env_path.with_suffix(".models.json"),
            "launch_catalogs": launch_catalogs,
            "token_calls": token_calls,
            "warnings": warnings,
        }


class TestCustomCatalogModels:
    def _catalog(self, path, slugs):
        path.write_text(
            json.dumps({"models": [{"slug": slug, "visibility": "list"} for slug in slugs]}),
            encoding="utf-8",
        )
        return path

    def _settings(self, tmp_path, monkeypatch, *, managed=None, cli=None, default=None):
        home = tmp_path / "codex-home"
        home.mkdir()
        monkeypatch.setenv("CODEX_HOME", str(home))
        managed_path = tmp_path / "managed_config.toml"
        cli_path = home / "ucode.config.toml"
        default_path = home / "config.toml"
        for path, catalog in (
            (managed_path, managed),
            (cli_path, cli),
            (default_path, default),
        ):
            if catalog:
                text = "model_catalog_json = " + json.dumps(str(catalog)) + "\n"
            else:
                text = 'model = "gpt-5"\n'
            path.write_text(text, encoding="utf-8")
        monkeypatch.setattr(codex_config, "codex_managed_config_path", lambda: managed_path)
        monkeypatch.setattr(codex_config, "DEFAULT_CODEX_CONFIG_PATH", cli_path)

    def _catalog_with_visibility(self, path, rows):
        path.write_text(
            json.dumps({"models": [{"slug": slug, "visibility": vis} for slug, vis in rows]}),
            encoding="utf-8",
        )
        return path


class TestInterposerSession:
    def _turn_start(self, model: str, thread_id: str = "t1", prompt: str = "Fix the parser") -> str:
        return json.dumps(
            {
                "method": codex_interposer.TURN_START,
                "id": 1,
                "params": {
                    "threadId": thread_id,
                    "input": [{"type": "text", "text": prompt}],
                    "model": model,
                },
            }
        )

    def test_switches_first_turn(self):
        sess = codex_interposer._Session("gpt-5.5", log=lambda _m: None)
        result = sess.on_tui_frame(self._turn_start("system.ai.gpt-5-6-luna"))
        assert json.loads(result.frame)["params"]["model"] == "gpt-5.5"
        assert result.needs_settings_update

    def test_does_not_schedule_notification_when_model_is_already_selected(self):
        sess = codex_interposer._Session("gpt-5.5", log=lambda _m: None)
        frame = self._turn_start("gpt-5.5")
        assert sess.on_tui_frame(frame) == codex_interposer.TuiFrameResult(
            frame, needs_settings_update=False
        )
        assert sess.on_engine_frame(self._turn_started("turn-1")) == []
        later_selection = self._turn_start("gpt-5.6")
        assert sess.on_tui_frame(later_selection) == codex_interposer.TuiFrameResult(
            later_selection, needs_settings_update=False
        )

    def test_non_turn_frames_pass_through(self):
        sess = codex_interposer._Session("gpt-5.5", log=lambda _m: None)
        frame = json.dumps({"method": "initialize", "id": 1, "params": {}})
        assert sess.on_tui_frame(frame) == codex_interposer.TuiFrameResult(
            frame, needs_settings_update=False
        )

    def _turn_started(self, turn_id: str, thread_id: str = "t1") -> str:
        return json.dumps(
            {
                "method": codex_interposer.TURN_STARTED,
                "params": {"threadId": thread_id, "turn": {"id": turn_id}},
            }
        )

    def test_injects_note_when_switched_turn_starts(self):
        sess = codex_interposer._Session("gpt-5.5", log=lambda _m: None)
        sess.on_tui_frame(self._turn_start("luna"))
        injected = sess.on_engine_frame(self._turn_started("turn-1"))
        settings = next(m for m in injected if m["method"] == codex_interposer.SETTINGS_UPDATED)
        assert settings["params"]["threadId"] == "t1"
        assert settings["params"]["threadSettings"]["model"] == "gpt-5.5"

    def test_injects_switch_note_as_agent_message_when_message_set(self):
        sess = codex_interposer._Session(
            "gpt-5.5", log=lambda _m: None, switch_message="selected glm-5-2 because X"
        )
        sess.on_tui_frame(self._turn_start("luna"))
        injected = sess.on_engine_frame(self._turn_started("turn-1"))
        started = next(m for m in injected if m["method"] == codex_interposer.ITEM_STARTED)
        completed = next(m for m in injected if m["method"] == codex_interposer.ITEM_COMPLETED)
        assert started["params"]["turnId"] == "turn-1"
        assert completed["params"]["turnId"] == "turn-1"
        for frame in (started, completed):
            item = frame["params"]["item"]
            assert item["type"] == "agentMessage"
            assert item["text"] == "selected glm-5-2 because X"
        assert started["params"]["item"]["id"] == completed["params"]["item"]["id"]

    def test_no_note_without_message(self):
        sess = codex_interposer._Session("gpt-5.5", log=lambda _m: None)
        sess.on_tui_frame(self._turn_start("luna"))
        injected = sess.on_engine_frame(self._turn_started("turn-1"))
        assert [m["method"] for m in injected] == [codex_interposer.SETTINGS_UPDATED]

    def test_routes_only_first_turn_and_preserves_later_model_selection(self):
        sess = codex_interposer._Session("gpt-5.5", log=lambda _m: None)
        sess.on_tui_frame(self._turn_start("luna"))
        assert sess.on_engine_frame(self._turn_started("turn-1"))
        second_turn = self._turn_start("luna")
        assert sess.on_tui_frame(second_turn) == codex_interposer.TuiFrameResult(
            second_turn, needs_settings_update=False
        )
        assert sess.on_engine_frame(self._turn_started("turn-2")) == []

    def test_routes_first_prompt_and_uses_returned_model_and_rationale(self):
        calls = []

        def select(prompt):
            calls.append(prompt)
            return (
                codex_interposer.routing.RoutingDecision(
                    model="claude-opus-4-8",
                    rationale="Task classified as bugfix.",
                ),
                None,
            )

        sess = codex_interposer._Session(
            None,
            log=lambda _m: None,
            available_models=["claude-opus-4-8", "gpt-5.5"],
            route_decision=select,
            switch_message_fn=v2.format_routing_notice,
        )

        result = sess.on_tui_frame(self._turn_start("gpt-5.5", prompt="Fix issue #42"))

        assert calls == ["Fix issue #42"]
        assert json.loads(result.frame)["params"]["model"] == "claude-opus-4-8"
        assert result.needs_settings_update
        assert "Task classified as bugfix." in sess.switch_message

    def test_maps_selected_uc_gpt_model_and_shows_routing_notice(self):
        def select(_prompt):
            return (
                codex_interposer.routing.RoutingDecision(
                    model="system.ai.gpt-5-6-luna",
                    rationale="Trivial task.",
                ),
                None,
            )

        sess = codex_interposer._Session(
            None,
            log=lambda _m: None,
            route_decision=select,
            switch_message_fn=v2._switch_message,
        )
        frame = self._turn_start("system.ai.gpt-5-6-luna")

        result = sess.on_tui_frame(frame)
        assert json.loads(result.frame)["params"]["model"] == "gpt-5.6-luna"
        injected = sess.on_engine_frame(self._turn_started("turn-1"))

        assert [message["method"] for message in injected] == [
            codex_interposer.SETTINGS_UPDATED,
            codex_interposer.ITEM_STARTED,
            codex_interposer.ITEM_COMPLETED,
        ]
        assert "Selected Model : gpt-5.6-luna" in (injected[1]["params"]["item"]["text"])

    def test_routes_first_prompt_to_oss_model(self):
        def select(_prompt):
            return (
                codex_interposer.routing.RoutingDecision(
                    model="system.ai.glm-5-2",
                    rationale="Short isolated task.",
                ),
                None,
            )

        sess = codex_interposer._Session(
            None,
            log=lambda _m: None,
            available_models=["system.ai.gpt-5-6-sol", "system.ai.glm-5-2"],
            route_decision=select,
            switch_message_fn=v2._switch_message,
        )

        result = sess.on_tui_frame(self._turn_start("system.ai.gpt-5-6-sol"))

        assert json.loads(result.frame)["params"]["model"] == "system.ai.glm-5-2"
        assert result.needs_settings_update
        assert "Selected Model : system.ai.glm-5-2" in sess.switch_message

    def test_router_failure_keeps_original_model(self):
        sess = codex_interposer._Session(
            None,
            log=lambda _m: None,
            route_decision=lambda prompt: (None, "router unavailable"),
        )
        frame = self._turn_start("gpt-start")

        assert sess.on_tui_frame(frame) == codex_interposer.TuiFrameResult(
            frame, needs_settings_update=False
        )

    def test_rewrites_nested_collaboration_mode_model(self):
        """The app-server re-derives the thread model from
        collaborationMode.settings.model on every turn/start, so the
        interposer must rewrite that nested field too — not just the
        top-level ``model`` field."""
        sess = codex_interposer._Session(
            None,
            log=lambda _m: None,
            route_decision=lambda _p: (
                codex_interposer.routing.RoutingDecision(
                    model="gpt-5.6-luna",
                    rationale="trivial",
                ),
                None,
            ),
            switch_message_fn=v2._switch_message,
        )
        frame = json.dumps(
            {
                "method": codex_interposer.TURN_START,
                "id": 1,
                "params": {
                    "threadId": "t1",
                    "input": [{"type": "text", "text": "hello"}],
                    "model": "gpt-6-astra",
                    "collaborationMode": {
                        "mode": "default",
                        "settings": {
                            "model": "gpt-6-astra",
                            "reasoning_effort": "high",
                        },
                    },
                },
            }
        )
        result = sess.on_tui_frame(frame)
        parsed = json.loads(result.frame)
        assert parsed["params"]["model"] == "gpt-5.6-luna"
        assert parsed["params"]["collaborationMode"]["settings"]["model"] == "gpt-5.6-luna"
        assert result.needs_settings_update
