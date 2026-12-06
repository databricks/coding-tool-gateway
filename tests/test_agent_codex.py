"""Tests for agents/codex.py."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from ucode import custom_oauth, managed_files
from ucode.agents import LaunchOptions, codex
from ucode.config_io import read_toml_safe

WS = "https://example.databricks.com"


class TestCodexSpec:
    def test_binary(self):
        assert codex.SPEC["binary"] == "codex"

    def test_package(self):
        assert codex.SPEC["package"] == "@openai/codex"

    def test_display(self):
        assert codex.SPEC["display"] == "Codex"


class TestRenderOverlay:
    def test_uses_profile_file_shape_without_legacy_profiles(self):
        overlay = codex.render_overlay(WS)
        assert "profile" not in overlay
        assert "profiles" not in overlay

    def test_sets_model_provider(self):
        overlay = codex.render_overlay(WS)
        assert overlay["model_provider"] == "Databricks"

    def test_sets_model_when_provided(self):
        overlay = codex.render_overlay(WS, "databricks-gpt-5")
        assert overlay["model"] == "databricks-gpt-5"

    def test_provider_base_url(self):
        overlay = codex.render_overlay(WS)
        provider = overlay["model_providers"]["Databricks"]
        assert provider["base_url"] == f"{WS}/ai-gateway/codex/v1"

    def test_provider_wire_api(self):
        overlay = codex.render_overlay(WS)
        provider = overlay["model_providers"]["Databricks"]
        assert provider["wire_api"] == "responses"

    def test_auth_contains_workspace(self):
        overlay = codex.render_overlay(WS)
        auth = overlay["model_providers"]["Databricks"]["auth"]
        assert any(WS in arg for arg in auth["args"])

    def test_auth_uses_custom_oauth_options(self):
        overlay = codex.render_overlay(
            WS,
            custom_oauth={
                "client_id": "custom-client",
                "redirect_url": "http://localhost:8020/callback",
                "scopes": ["offline_access", "model-serving"],
            },
        )
        auth = overlay["model_providers"]["Databricks"]["auth"]
        assert auth["args"] == [
            "auth-token",
            "--host",
            WS,
            "--client-id",
            "custom-client",
            "--redirect-url",
            "http://localhost:8020/callback",
            "--scopes",
            "offline_access,model-serving",
        ]

    def test_auth_refresh_interval(self):
        overlay = codex.render_overlay(WS)
        auth = overlay["model_providers"]["Databricks"]["auth"]
        assert auth["refresh_interval_ms"] == 900_000

    @pytest.mark.parametrize("render", [codex.render_overlay, codex.render_legacy_overlay])
    @pytest.mark.parametrize("custom", [False, True])
    def test_auth_timeout_allows_browser_login(self, render, custom):
        config = (
            {
                "client_id": "custom-client",
                "redirect_url": "http://localhost:8020/callback",
                "scopes": ["offline_access", "model-serving"],
            }
            if custom
            else None
        )
        overlay = render(WS, custom_oauth=config)
        auth = overlay["model_providers"][codex.CODEX_MODEL_PROVIDER_NAME]["auth"]
        assert auth["timeout_ms"] == 180_000
        assert ("--browser-login" in auth["args"]) is not custom

    @pytest.mark.parametrize("render", [codex.render_overlay, codex.render_legacy_overlay])
    def test_pat_auth_skips_browser_login(self, render):
        overlay = render(WS, use_pat=True)
        auth = overlay["model_providers"][codex.CODEX_MODEL_PROVIDER_NAME]["auth"]
        assert auth["timeout_ms"] == 5000
        assert "--browser-login" not in auth["args"]

    def test_provider_adds_routing_header(self):
        overlay = codex.render_overlay(WS, provider="main.aarushi.aarushi-openai")
        headers = overlay["model_providers"]["Databricks"]["http_headers"]
        assert headers["Databricks-Model-Provider-Service"] == "main.aarushi.aarushi-openai"

    def test_provider_omits_model(self):
        overlay = codex.render_overlay(WS, model=None, provider="main.aarushi.aarushi-openai")
        assert "model" not in overlay

    def test_no_provider_header_without_flag(self):
        overlay = codex.render_overlay(WS)
        headers = overlay["model_providers"]["Databricks"]["http_headers"]
        assert "Databricks-Model-Provider-Service" not in headers

    def test_parent_adds_discovery_header(self):
        overlay = codex.render_overlay(WS, parent_schema="main.default")
        headers = overlay["model_providers"]["Databricks"]["http_headers"]
        assert headers["Databricks-Model-Service-Parent-Schema"] == "main.default"

    def test_managed_http_headers_added(self):
        overlay = codex.render_overlay(
            WS, managed_http_headers={"x-databricks-workspace": "eng-ml-inference"}
        )
        headers = overlay["model_providers"]["Databricks"]["http_headers"]
        assert headers["x-databricks-workspace"] == "eng-ml-inference"
        assert "User-Agent" in headers  # ucode's own header is retained alongside.


class TestRenderOverlayUserAgent:
    def test_managed_keys_include_http_headers(self):
        # Revert must clean up the new key.
        assert ["model_providers", "Databricks", "http_headers"] in codex.MANAGED_KEYS
        assert ["model_catalog_json"] not in codex.MANAGED_KEYS


class TestCodexRevertLegacySharedConfig:
    def test_strips_ucode_app_catalog_reference(self, capsys):
        shared_path = codex.CODEX_CONFIG_PATH.parent / "config.toml"
        shared_path.parent.mkdir()
        catalog_path = codex.CODEX_MODEL_CATALOG_PATH
        catalog_path.write_text("{}", encoding="utf-8")
        launch_catalog = codex._model_catalog_path("https://example.com", "provider")
        launch_catalog.write_text("{}", encoding="utf-8")
        shared_path.write_text(
            "model_catalog_json = "
            + json.dumps(str(catalog_path))
            + '\npersonality = "friendly"\n',
            encoding="utf-8",
        )
        assert codex.revert_legacy_shared_config() is True

        assert read_toml_safe(shared_path) == {"personality": "friendly"}
        assert not catalog_path.exists()
        assert not launch_catalog.exists()
        assert "codex app-server daemon restart" in " ".join(capsys.readouterr().err.split())


class TestCodexAppCatalog:
    def test_publish_refresh_and_reattach_preserve_settings_and_report_restart(self, capsys):
        shared_path = codex.CODEX_CONFIG_PATH.parent / "config.toml"
        shared_path.parent.mkdir()
        original = '# User settings\nmodel = "gpt-user"\n'
        shared_path.write_text(original, encoding="utf-8")
        first_catalog = {"models": [{"slug": "first-model"}]}
        second_catalog = {"models": [{"slug": "second-model"}]}

        codex.sync_app_model_catalog(first_catalog)
        first_config = shared_path.read_text()
        assert "# User settings" in first_config
        assert read_toml_safe(shared_path) == {
            "model": "gpt-user",
            "model_catalog_json": str(codex.CODEX_MODEL_CATALOG_PATH),
        }
        assert json.loads(codex.CODEX_MODEL_CATALOG_PATH.read_text()) == first_catalog
        published = capsys.readouterr()
        assert published.out == ""
        assert "codex app-server daemon restart" in " ".join(published.err.split())
        assert "After active tasks finish" in published.err

        codex.sync_app_model_catalog(first_catalog)
        unchanged = capsys.readouterr()
        assert unchanged.out == unchanged.err == ""

        codex.sync_app_model_catalog(second_catalog)
        assert shared_path.read_text() == first_config
        assert json.loads(codex.CODEX_MODEL_CATALOG_PATH.read_text()) == second_catalog
        refreshed = capsys.readouterr()
        assert refreshed.out == ""
        assert "codex app-server daemon restart" in " ".join(refreshed.err.split())

        # Reattaching an unchanged catalog also requires a server restart.
        shared_path.write_text(original, encoding="utf-8")
        codex.sync_app_model_catalog(second_catalog)
        assert shared_path.read_text() == first_config
        assert "codex app-server daemon restart" in " ".join(capsys.readouterr().err.split())

    def test_invalid_shared_config_is_not_overwritten(self):
        shared_path = codex.CODEX_CONFIG_PATH.parent / "config.toml"
        shared_path.parent.mkdir()
        original = 'model = "unfinished\n'
        shared_path.write_text(original, encoding="utf-8")
        codex.CODEX_MODEL_CATALOG_PATH.write_text("previous catalog", encoding="utf-8")

        with pytest.raises(RuntimeError, match="Cannot update Codex App settings"):
            codex.sync_app_model_catalog({"models": [{"slug": "gpt-mps"}]})

        assert shared_path.read_text() == original
        assert codex.CODEX_MODEL_CATALOG_PATH.read_text() == "previous catalog"

    @pytest.mark.parametrize("previous_catalog", [False, True])
    def test_custom_provider_keeps_its_own_model_discovery(self, previous_catalog, capsys):
        if previous_catalog:
            codex.sync_app_model_catalog({"models": [{"slug": "previous"}]})
        shared_path = codex.CODEX_CONFIG_PATH.parent / "config.toml"
        shared_path.parent.mkdir(exist_ok=True)
        original = '# User settings\nmodel_provider = "custom"\nmodel = "user-model"\n'
        shared_path.write_text(
            original
            + (
                "model_catalog_json = " + json.dumps(str(codex.CODEX_MODEL_CATALOG_PATH)) + "\n"
                if previous_catalog
                else ""
            ),
            encoding="utf-8",
        )

        capsys.readouterr()
        codex.sync_app_model_catalog({"models": [{"slug": "gpt-mps"}]})

        assert shared_path.read_text() == original
        output = capsys.readouterr().err
        if previous_catalog:
            assert "daemon restart" in " ".join(output.split())
        else:
            assert "daemon restart" not in output

    def test_revert_preserves_subsequent_user_catalog(self, tmp_path):
        codex.sync_app_model_catalog({"models": [{"slug": "gpt-mps"}]})
        shared_path = codex.CODEX_CONFIG_PATH.parent / "config.toml"
        original = 'model_catalog_json = "/user/models.json"\n'
        shared_path.write_text(original, encoding="utf-8")

        assert codex.revert_legacy_shared_config() is False
        assert shared_path.read_text() == original


class TestCodexDefaultModel:
    @pytest.fixture(autouse=True)
    def _isolate_profile_config(self, tmp_path, monkeypatch):
        monkeypatch.setattr(codex, "CODEX_CONFIG_PATH", tmp_path / "ucode.config.toml")
        monkeypatch.setattr(codex, "CODEX_BACKUP_PATH", tmp_path / "backup.toml")

    def test_reads_without_touching_profile_model_preferences(self, tmp_path):
        original = 'model = "gpt-5.6-sol"\nmodel_reasoning_effort = "medium"\n'
        codex.CODEX_CONFIG_PATH.write_text(original, encoding="utf-8")

        assert codex.default_model({"codex_models": ["system.ai.gpt-5-6-luna"]}) is None
        assert codex.CODEX_CONFIG_PATH.read_text(encoding="utf-8") == original

    def test_none_when_no_configured_model(self):
        assert codex.default_model({}) is None

    def test_managed_default_model_takes_priority(self):
        state = {
            "codex_default_model": "admin-chosen-default",
            "codex_models": ["databricks-gpt-5-5"],
        }
        assert codex.default_model(state) == "admin-chosen-default"


class TestCodexValidateCmd:
    def test_starts_with_binary(self):
        cmd = codex.validate_cmd("codex")
        assert cmd[0] == "codex"

    def test_uses_exec_subcommand(self):
        cmd = codex.validate_cmd("codex")
        assert "exec" in cmd

    def test_uses_ucode_profile(self):
        cmd = codex.validate_cmd("codex")
        assert cmd[:3] == ["codex", "--profile", "ucode"]

    def test_has_prompt(self):
        cmd = codex.validate_cmd("codex")
        assert len(cmd) > 2

    def test_skips_git_repo_check(self):
        # Validation runs in arbitrary cwd (e.g., ~/Documents); without this
        # flag Codex refuses to run outside a trusted/git directory.
        cmd = codex.validate_cmd("codex")
        assert "--skip-git-repo-check" in cmd


class TestCodexLaunch:
    """Launches use the configuration layout supported by the installed Codex."""

    @staticmethod
    def _patch(tmp_path, monkeypatch):
        profile_path = tmp_path / "ucode.config.toml"
        profile_path.write_text(
            'model_provider = "Databricks"\n\n'
            "[model_providers.Databricks]\n"
            'name = "Databricks Unity Gateway"\n'
            'base_url = "https://example.databricks.com/ai-gateway/codex/v1"\n'
            'wire_api = "responses"\n',
            encoding="utf-8",
        )
        launches: list[list[str]] = []
        monkeypatch.setattr(codex, "CODEX_CONFIG_PATH", profile_path)
        monkeypatch.setattr(codex, "agent_version", lambda binary: "0.134.0")
        monkeypatch.setattr(codex, "exec_or_spawn", lambda argv: launches.append(argv))
        monkeypatch.setattr(
            custom_oauth,
            "get_databricks_token",
            lambda workspace, profile=None, force_refresh=False: "tok",
        )
        monkeypatch.setattr(codex, "clear_model_preferences", lambda state: False)
        # These launch tests isolate the real-binary validation boundary; its
        # subprocess contract is covered in test_codex_catalog.py.
        monkeypatch.setattr(codex, "validate_codex_catalog", lambda binary, catalog: None)
        monkeypatch.setattr(codex, "user_mcp_config_path", lambda: tmp_path / "user.config.toml")
        monkeypatch.setattr(codex, "read_managed_mcp_urls", lambda: {})
        monkeypatch.setattr(
            codex,
            "get_model_provider_service",
            lambda name, workspace, token: ({"name": name, "provider_type": "openai"}, None),
        )
        return launches

    def _launch_with_provider_type(self, tmp_path, monkeypatch, provider_type, state=None):
        launches = self._patch(tmp_path, monkeypatch)
        monkeypatch.setattr(codex, "CODEX_MODEL_CATALOG_PATH", tmp_path / "app-catalog.json")
        monkeypatch.setattr(
            codex, "_model_catalog_path", lambda workspace, scope: tmp_path / "m.json"
        )
        monkeypatch.setattr(
            codex, "_fetch_codex_model_catalog", lambda *a, **k: {"models": [{"slug": "m"}]}
        )
        monkeypatch.setattr(
            codex,
            "get_model_provider_service",
            lambda name, workspace, token: ({"name": name, "provider_type": provider_type}, None),
        )
        codex.launch(
            {"workspace": WS, "_codex_launch_provider": "main.default.svc", **(state or {})},
            [],
            options=LaunchOptions(),
        )
        return launches[0]

    def test_catalog_write_is_complete_and_atomic(self, tmp_path):
        path = tmp_path / "models.json"
        catalog = {"models": [{"slug": "gpt-mps"}]}

        codex._write_model_catalog(path, catalog)

        assert json.loads(path.read_text(encoding="utf-8")) == catalog
        assert list(tmp_path.glob(".models.json.*.tmp")) == []


class TestCodexManagedConfig:
    """Every normal configuration also reconciles Codex's OS-managed config."""

    def _patch(self, tmp_path, monkeypatch):
        config_path = tmp_path / ".codex" / "ucode.config.toml"
        managed_path = tmp_path / "etc-codex" / "managed_config.toml"
        monkeypatch.setattr(codex, "CODEX_CONFIG_PATH", config_path)
        monkeypatch.setattr(codex, "CODEX_BACKUP_PATH", tmp_path / "codex-ucode-config.backup.toml")
        monkeypatch.setattr(codex, "agent_version", lambda binary: "0.134.0")
        monkeypatch.setattr(codex, "save_state", lambda state: None)
        monkeypatch.setattr(codex, "managed_writes_allowed", lambda: True)
        # Deterministic managed path + a mocked sudo writer that writes straight to disk, so the test
        # can read the TOML back and NO real sudo/`/etc` write ever happens.
        monkeypatch.setattr(codex, "codex_managed_config_path", lambda: managed_path)

        def fake_write_managed(path, text, **kwargs):
            Path(path).parent.mkdir(parents=True, exist_ok=True)
            Path(path).write_text(text, encoding="utf-8")
            return "written"

        monkeypatch.setattr(managed_files, "_privileged_replace", fake_write_managed)
        monkeypatch.setattr(
            managed_files, "_privileged_remove", lambda path: path.unlink(missing_ok=True)
        )
        monkeypatch.setattr(managed_files, "managed_files_supported", lambda: True)
        monkeypatch.setattr(managed_files, "managed_writes_allowed", lambda **kwargs: True)
        return config_path, managed_path

    CATALOG = {"models": [{"slug": "gpt-5", "visibility": "list"}]}

    def _patch_catalog(self, tmp_path, monkeypatch, managed_path):
        """Stub the catalog builder and the privileged writer; returns ug's catalog path."""
        monkeypatch.setattr(codex, "prepare_codex_catalog", lambda *a, **kw: self.CATALOG)

        def fake_privileged(files, **kwargs):
            for path, text in files.items():
                if text is None:
                    path.unlink(missing_ok=True)
                else:
                    path.parent.mkdir(parents=True, exist_ok=True)
                    path.write_text(text, encoding="utf-8")

        monkeypatch.setattr(codex, "reconcile_privileged_files", fake_privileged)
        monkeypatch.setattr(managed_files, "reconcile_privileged_files", fake_privileged)
        return managed_path.parent / codex.MANAGED_MODEL_CATALOG_NAME

    def _sudo_counting_env(self, tmp_path, monkeypatch, *, non_interactive=False):
        """Real reconcile flow (semantic no-op check included) with sudo writes counted."""
        config_path = tmp_path / ".codex" / "ucode.config.toml"
        managed_path = tmp_path / "etc-codex" / "managed_config.toml"
        sudo_writes: list[str] = []
        monkeypatch.setattr(codex, "CODEX_CONFIG_PATH", config_path)
        monkeypatch.setattr(codex, "CODEX_BACKUP_PATH", tmp_path / "codex-ucode-config.backup.toml")
        monkeypatch.setattr(codex, "agent_version", lambda binary: "0.134.0")
        monkeypatch.setattr(codex, "save_state", lambda state: None)
        monkeypatch.setattr(codex, "managed_writes_allowed", lambda: not non_interactive)
        monkeypatch.setattr(codex, "codex_managed_config_path", lambda: managed_path)
        monkeypatch.setattr(managed_files, "managed_files_supported", lambda: True)
        monkeypatch.setattr(managed_files, "current_os", lambda: managed_files.OS.LINUX)
        monkeypatch.setattr(managed_files.sys.stdin, "isatty", lambda: not non_interactive)
        monkeypatch.setattr(managed_files, "MANAGED_BACKUP_DIR", tmp_path / "managed-backups")
        monkeypatch.setattr(
            managed_files, "MANAGED_BACKUP_MANIFEST_PATH", tmp_path / "managed-backups" / "m.json"
        )

        if non_interactive:
            monkeypatch.setattr(
                managed_files,
                "_print_managed_write_permission",
                lambda *args: pytest.fail("headless repair must not ask for a password"),
            )

        def _write(target, text):
            assert target in (
                managed_path,
                managed_path.with_name(codex.MANAGED_MODEL_CATALOG_NAME),
                managed_files.CODEX_SYSTEM_CONFIG_PATH,
                managed_files.CODEX_SYSTEM_REQUIREMENTS_PATH,
            )
            sudo_writes.append(text)
            Path(target).parent.mkdir(parents=True, exist_ok=True)
            Path(target).write_text(text, encoding="utf-8")

        monkeypatch.setattr(managed_files, "_sudo_replace", _write)
        monkeypatch.setattr(managed_files, "_privileged_remove", lambda path: path.unlink())
        monkeypatch.setitem(
            managed_files._SUDO_REPLACE_TARGETS,
            managed_files.OS.LINUX,
            frozenset({managed_path.with_name(codex.MANAGED_MODEL_CATALOG_NAME)}),
        )
        return managed_path, sudo_writes

    def _headless_configure(self, tmp_path, monkeypatch):
        """A headless `ug configure`: no terminal, and the real write policy."""
        managed_path, sudo_writes = self._sudo_counting_env(
            tmp_path, monkeypatch, non_interactive=True
        )
        monkeypatch.setattr(codex, "managed_writes_allowed", managed_files.managed_writes_allowed)
        managed_files.request_explicit_managed_writes()
        return managed_path, sudo_writes


class TestWriteUserMcpServers:
    """Batched user-scope `[mcp_servers]` writes for the workspace-managed reconcile path."""

    @pytest.fixture(autouse=True)
    def _clear_codex_home_env(self, monkeypatch):
        monkeypatch.delenv("CODEX_HOME", raising=False)
