"""Tests for MCP server registration."""

from __future__ import annotations

import json

import pytest

from ucode import mcp
from ucode.agents import claude

WS = "https://example.databricks.com"
CLAUDE_STATE = {"workspace": WS, "available_tools": ["claude"]}
ALL_MCP_CLIENTS = ["claude", "codex", "gemini", "opencode", "copilot"]


class TestMcpChangeSummary:
    def test_added_and_removed_with_clients(self):
        summary = mcp._mcp_change_summary(["a", "b"], ["c"], ["claude", "codex"])
        assert summary == "Added 2, removed 1 MCP servers across Claude Code, Codex"

    def test_single_add_uses_singular_noun(self):
        summary = mcp._mcp_change_summary(["a"], [], ["claude"])
        assert summary == "Added 1 MCP server across Claude Code"

    def test_only_removed(self):
        summary = mcp._mcp_change_summary([], ["a"], ["claude"])
        assert summary == "Removed 1 MCP server across Claude Code"

    def test_no_changes_falls_back_to_saved(self):
        assert mcp._mcp_change_summary([], [], ["claude"]) == "Saved"


def test_mcp_only_client_is_available_without_model_configuration():
    state = {"workspace": WS, "mcp_clients": ["claude"]}
    assert mcp.configured_mcp_clients(state, ["claude", "codex"]) == ["claude"]


# The proxy argv every client registers as a stdio command. The leading element
# is the resolved `ug` binary path, so tests assert the tail (the stable part).
GH_URL = f"{WS}/api/2.0/mcp/external/github"
# A connection-backed Unity Gateway MCP service (3-part FQN) — the URL form that
# registers as direct HTTP for supported CIMD clients.
AIGW_MCP_URL = f"{WS}/ai-gateway/mcp-services/system.ai.github"
PROXY_TAIL = ["mcp-proxy", "--url", GH_URL, "--host", WS, "--profile", "p"]


def _unwrap(text: str) -> str:
    """Collapse rich's line-wrapping so assertions match regardless of terminal width."""
    return " ".join(text.split())


def _proxy_argv() -> list[str]:
    from ucode.databricks import build_mcp_proxy_argv

    return build_mcp_proxy_argv(GH_URL, WS, "p")


class TestBuildMcpProxyArgv:
    def test_use_pat_appends_flag_and_profile_optional(self):
        from ucode.databricks import build_mcp_proxy_argv

        with_pat = build_mcp_proxy_argv(GH_URL, WS, "p", use_pat=True)
        assert with_pat[-1] == "--use-pat"
        no_profile = build_mcp_proxy_argv(GH_URL, WS, None)
        assert "--profile" not in no_profile


_ADD_MCP_SERVER_HELPERS = {
    "claude": lambda: claude.add_claude_mcp_server("exa", _proxy_argv()),
    "claude-http": lambda: claude.add_claude_http_mcp_server("exa", GH_URL),
    "codex": lambda: mcp.add_codex_mcp_server("exa", _proxy_argv()),
    "gemini": lambda: mcp.add_gemini_mcp_server("exa", _proxy_argv()),
}


class TestCursorMcpClient:
    def test_cursor_registered_as_mcp_only_client(self):
        assert "cursor" in mcp.MCP_CLIENTS
        assert mcp.MCP_CLIENTS["cursor"]["binary"] == "cursor-agent"
        assert "cursor" in mcp.MCP_ONLY_CLIENTS

    def test_eligible_when_installed_even_without_configured_tools(self):
        # Cursor is MCP-only: it never appears in available_tools, so eligibility
        # rests on the binary being installed (MCP_ONLY_CLIENTS).
        clients = mcp.configured_mcp_clients({"available_tools": ["claude"]}, ["claude", "cursor"])
        assert "cursor" in clients

    def test_skipped_when_binary_not_installed(self):
        clients = mcp.configured_mcp_clients({"available_tools": ["claude"]}, ["claude"])
        assert "cursor" not in clients


class TestKiloMcpClient:
    def test_kilo_registered_in_mcp_clients(self):
        assert "kilo" in mcp.MCP_CLIENTS
        assert mcp.MCP_CLIENTS["kilo"]["binary"] == "kilo"
        assert mcp.MCP_CLIENTS["kilo"]["list_command"] == "kilo mcp list"

    def test_kilo_in_client_modules(self):
        assert mcp._MCP_CLIENT_MODULES["kilo"] is mcp.kilo

    def test_kilo_cli_env_pins_xdg_config_home(self):
        # `kilo mcp list` must read ug's isolated config dir, so the env ug runs it
        # with pins XDG_CONFIG_HOME to the same dir kilo.build_runtime_env uses.
        env = mcp._kilo_cli_env()
        assert env["XDG_CONFIG_HOME"] == str(mcp.kilo.KILO_XDG_CONFIG_HOME)

    def test_parses_kilo_tree_mcp_list_output(self):
        # Kilo prints `●  <glyph> <name> <status>` rows with indented `│` detail lines
        # (the proxy command, which must NOT be parsed as a server).
        output = (
            "┌  MCP Servers\n"
            "│\n"
            "●  ✗ system-ai-atlassian failed\n"
            "│      Failed to get tools\n"
            "│      /path/ug mcp-proxy --url https://ws/ai-gateway/.../system.ai.atlassian\n"
            "│\n"
            "●  ✓ system-ai-dbsql connected\n"
            "│      /path/ug mcp-proxy --url https://ws/ai-gateway/.../system.ai.dbsql\n"
            "└  2 server(s)\n"
        )
        assert mcp.parse_mcp_list_output("kilo", output) == {
            "system-ai-atlassian": mcp.LIVE_FAILED,
            "system-ai-dbsql": mcp.LIVE_CONNECTED,
        }

    def test_kilo_empty_listing_parses_to_no_servers(self):
        assert mcp.parse_mcp_list_output("kilo", "▲  No MCP servers configured") == {}

    def test_parses_antigravity_mcp_list_table(self):
        # Captured from agy 1.4.9: an upper-case header and an enabled/disabled state column.
        output = (
            "NAME  TYPE   STATUS    COMMAND/URL\n"
            "s1    stdio  disabled  /bin/echo x\n"
            "s2    stdio  enabled   /path/ug mcp-proxy --url https://ws/x\n"
        )
        assert mcp.parse_mcp_list_output("antigravity", output) == {
            "s1": mcp.LIVE_DISABLED,
            "s2": mcp.LIVE_ENABLED,
        }

    def test_antigravity_empty_listing_parses_to_no_servers(self):
        assert mcp.parse_mcp_list_output("antigravity", "No MCP servers configured.") == {}

    def test_managed_entry_builds_via_kilo_module(self):
        argv = mcp.build_mcp_proxy_argv(GH_URL, WS, None, use_pat=False)
        assert mcp._managed_mcp_entry(
            "kilo", GH_URL, WS, None, use_pat=False, always_load=False, http_client=None
        ) == mcp.kilo.build_mcp_server_entry(argv)


class TestMcpPicker:
    def test_picker_marks_configured_servers(self):
        choices = mcp.build_mcp_picker_choices(
            ["github-mcp"],
            [],
            [],
            [{"name": "github-mcp", "url": f"{WS}/api/2.0/mcp/external/github-mcp"}],
        )
        choices_by_title = {choice.title: choice for choice in choices}
        assert choices_by_title["Connection: github-mcp"].checked is True
        # Databricks SQL is not promoted as an up-front picker entry.
        assert "Databricks SQL" not in choices_by_title

    def test_additive_picker_hides_configured_servers(self):
        """In `ucode mcp add` an already-configured server has nothing to add, so it's hidden
        entirely — the picker lists only servers you can add."""
        choices = mcp.build_mcp_picker_choices(
            ["github-mcp", "slack-mcp"],
            [],
            [],
            [{"name": "github-mcp", "url": f"{WS}/api/2.0/mcp/external/github-mcp"}],
            additive=True,
        )
        choices_by_title = {choice.title: choice for choice in choices}
        # The already-configured server is gone; only the addable one remains.
        assert "Connection: github-mcp" not in choices_by_title
        assert choices_by_title["Connection: slack-mcp"].disabled is None

    def test_picker_is_empty_when_nothing_discovered_or_configured(self):
        # Databricks SQL is no longer a hardcoded fallback entry, so with nothing to
        # show the picker is empty (the caller prints the "nothing selected" hint).
        assert mcp.build_mcp_picker_choices([], [], [], []) == []

    def test_picker_lists_discovered_genie_spaces(self):
        choices = mcp.build_mcp_picker_choices(
            ["github-mcp"],
            [
                {
                    "name": "databricks-genie-space-1",
                    "title": "First Space",
                    "url": f"{WS}/api/2.0/mcp/genie/space-1",
                }
            ],
            [],
            [],
        )

        choices_by_title = {choice.title: choice for choice in choices}
        assert choices_by_title["Genie: First Space"].value == (
            f"{mcp.MCP_ADD_PREFIX}genie-space:space-1"
        )

    def test_discovers_apps_as_mcp_servers(self):
        assert mcp.app_mcp_servers(
            [
                {
                    "name": "mcp-my-app",
                    "url": "https://mcp-my-app.example.databricksapps.com",
                },
                {
                    "name": "regular-app",
                    "url": "https://regular-app.example.databricksapps.com",
                },
                {"name": "missing-url"},
            ]
        ) == [
            {
                "name": "databricks-app-mcp-my-app",
                "title": "mcp-my-app",
                "url": "https://mcp-my-app.example.databricksapps.com/mcp",
            }
        ]

    def test_picker_lists_discovered_app_mcps(self):
        choices = mcp.build_mcp_picker_choices(
            ["github-mcp"],
            [],
            [
                {
                    "name": "databricks-app-mcp-my-app",
                    "title": "mcp-my-app",
                    "url": "https://mcp-my-app.example.databricksapps.com/mcp",
                }
            ],
            [],
        )

        choices_by_title = {choice.title: choice for choice in choices}
        assert choices_by_title["App: mcp-my-app"].value == f"{mcp.MCP_ADD_PREFIX}app:mcp-my-app"

    def test_picker_keeps_saved_legacy_servers_for_removal(self):
        choices = mcp.build_mcp_picker_choices(
            [],
            [],
            [],
            [
                {
                    "name": "databricks-vector-search-main-search-docs",
                    "url": f"{WS}/api/2.0/mcp/vector-search/main/search/docs",
                }
            ],
        )

        choices_by_title = {choice.title: choice for choice in choices}
        assert choices_by_title["databricks-vector-search-main-search-docs"].checked is True


class TestManagedMcpEntry:
    """`_managed_mcp_entry` builds the exact on-disk entry each agent's CLI/config would write.

    Locks in the Claude HTTP+OAuth and `alwaysLoad` shapes (verified against the real CLI) so a
    future CLI change that desyncs them fails a test instead of silently."""

    MCP_URL = f"{WS}/ai-gateway/mcp-services/system.ai.github"

    def _argv(self):
        return mcp.build_mcp_proxy_argv(self.MCP_URL, WS, None, use_pat=False)

    def test_claude_stdio_when_no_http_client(self):
        e = mcp._managed_mcp_entry(
            "claude", self.MCP_URL, WS, None, use_pat=False, always_load=False, http_client=None
        )
        assert e["type"] == "stdio"
        assert e == mcp.claude.user_stdio_mcp_entry(self._argv())

    def test_claude_stdio_when_http_client_but_non_mcp_services_url(self):
        # http_client set, but a non-connection URL still uses the stdio proxy.
        url = f"{WS}/api/2.0/mcp/vector-search/main.docs"
        e = mcp._managed_mcp_entry(
            "claude",
            url,
            WS,
            None,
            use_pat=False,
            always_load=False,
            http_client=mcp.CLAUDE_CODE_CIMD_CLIENT_ID,
        )
        assert e["type"] == "stdio"

    def test_claude_always_load_stdio_entry(self):
        e = mcp._managed_mcp_entry(
            "claude", self.MCP_URL, WS, None, use_pat=False, always_load=True, http_client=None
        )
        assert e.get("alwaysLoad") is True and e["type"] == "stdio"
        assert e == mcp.claude.user_stdio_mcp_entry(self._argv(), always_load=True)

    def test_other_agents_use_stdio_proxy_entry(self):
        argv = self._argv()
        assert mcp._managed_mcp_entry(
            "codex", self.MCP_URL, WS, None, use_pat=False, always_load=False, http_client=None
        ) == mcp.codex.managed_mcp_entry(argv)
        assert mcp._managed_mcp_entry(
            "gemini", self.MCP_URL, WS, None, use_pat=False, always_load=False, http_client=None
        ) == mcp.gemini.build_mcp_server_entry(argv)
        assert mcp._managed_mcp_entry(
            "opencode", self.MCP_URL, WS, None, use_pat=False, always_load=False, http_client=None
        ) == mcp.opencode.build_mcp_server_entry(argv)


class TestConfigureMcpCommand:
    def test_mcp_service_choice_known_vs_unknown(self):
        # Unregistered -> an add-choice; already-registered -> a removable toggle in replace
        # mode, and read-only under `mcp add` since there is nothing to add.
        add = mcp._mcp_service_choice("mycat.sch.weather", set(), additive=False)
        assert (
            add.value == f"{mcp.MCP_ADD_PREFIX}{mcp.MCP_SERVICE_SELECTION_PREFIX}mycat.sch.weather"
        )
        toggle = mcp._mcp_service_choice("mycat.sch.weather", {"mycat-sch-weather"}, additive=False)
        assert toggle.value == "mycat-sch-weather" and toggle.checked
        readonly = mcp._mcp_service_choice(
            "mycat.sch.weather", {"mycat-sch-weather"}, additive=True
        )
        assert readonly.disabled == "Already configured"
        assert readonly.checked is False
        assert readonly.status == "✓ Configured"


class TestConfigureMcpServicesSubset:
    """`--location <schema> --names a,b,...` configures exactly the named subset."""

    def test_short_name_without_location_raises(self):
        try:
            mcp.configure_mcp_command(services={"github"})
        except RuntimeError as exc:
            assert "--location" in str(exc)
        else:
            raise AssertionError("expected RuntimeError for a bare short name without --location")

    def test_full_names_spanning_multiple_schemas_without_location_raises(self):
        try:
            mcp.configure_mcp_command(services={"system.ai.github", "other.cat.thing"})
        except RuntimeError as exc:
            assert "--location" in str(exc)
        else:
            raise AssertionError(
                "expected RuntimeError for multi-schema services without --location"
            )


def _find_skills(servers):
    return [s for s in servers if s.get("kind") == mcp.SKILLS_MCP_KIND]


def _by_client(clients, locations):
    return {client: list(locations) for client in clients}


class TestResolveSkillsMcpServers:
    def test_builds_single_canonical_entry(self):
        servers = mcp._resolve_skills_mcp_servers(
            WS, ["claude"], _by_client(["claude"], ["main.default"]), []
        )
        assert _find_skills(servers) == servers
        entry = servers[0]
        assert entry["name"] == mcp.SKILLS_MCP_SERVER_NAME
        assert entry["kind"] == mcp.SKILLS_MCP_KIND
        assert entry["skill_locations"] == ["main.default"]
        assert entry["url"] == f"{WS}/ai-gateway/skills/?schema=main.default"
        assert entry["auth"] == "proxy"
        assert entry["clients"] == ["claude"]

    def test_keeps_other_entries_and_rebuilds_to_one_skills_entry(self):
        service_entry = {
            "name": "system-ai-github",
            "url": f"{WS}/ai-gateway/mcp-services/system.ai.github",
            "auth": "env:OAUTH_TOKEN",
            "clients": ["claude"],
        }
        stale_skills = {
            "name": mcp.SKILLS_MCP_SERVER_NAME,
            "kind": mcp.SKILLS_MCP_KIND,
            "skill_locations": ["old.one"],
            "url": f"{WS}/ai-gateway/skills/?schema=old.one",
            "auth": "env:OAUTH_TOKEN",
            "clients": ["codex"],
        }
        servers = mcp._resolve_skills_mcp_servers(
            WS, ["claude"], _by_client(["claude"], ["a.b"]), [service_entry, stale_skills]
        )
        assert service_entry in servers
        skills = _find_skills(servers)
        assert len(skills) == 1
        # Prior skills clients merge with the newly-configured ones (order-stable).
        assert skills[0]["clients"] == ["codex", "claude"]

    def test_drops_entry_matching_skills_server_name_even_without_kind(self):
        old_named = {
            "name": mcp.SKILLS_MCP_SERVER_NAME,
            "url": f"{WS}/ai-gateway/skills/",
            "clients": ["claude"],
        }
        servers = mcp._resolve_skills_mcp_servers(
            WS, ["claude"], _by_client(["claude"], ["a.b"]), [old_named]
        )
        assert len(servers) == 1
        assert servers[0]["kind"] == mcp.SKILLS_MCP_KIND

    def test_url_derives_from_locations_not_stale_url(self):
        stale = {
            "name": mcp.SKILLS_MCP_SERVER_NAME,
            "kind": mcp.SKILLS_MCP_KIND,
            "skill_locations": ["old.one"],
            "url": f"{WS}/ai-gateway/skills/?schema=stale.value",
            "clients": ["claude"],
        }
        servers = mcp._resolve_skills_mcp_servers(
            WS, ["claude"], _by_client(["claude"], ["new.two"]), [stale]
        )
        assert servers[0]["url"] == f"{WS}/ai-gateway/skills/?schema=new.two"

    def test_empty_locations_yields_bare_route(self):
        servers = mcp._resolve_skills_mcp_servers(WS, ["claude"], [], [])
        assert servers[0]["skill_locations"] == []
        assert servers[0]["url"] == f"{WS}/ai-gateway/skills/"


def _skills_state(mcp_servers=None):
    state = {"workspace": WS, "available_tools": ["claude"]}
    if mcp_servers is not None:
        state["mcp_servers"] = mcp_servers
    return state


class TestSkillMcpLocations:
    def test_reads_locations_off_skills_entry(self):
        state = _skills_state(
            mcp._resolve_skills_mcp_servers(
                WS, ["claude"], _by_client(["claude"], ["A.a", "B.b"]), []
            )
        )
        assert mcp._skill_mcp_locations(state) == ["A.a", "B.b"]

    def test_empty_when_no_skills_entry(self):
        assert mcp._skill_mcp_locations(_skills_state([])) == []
        assert mcp._skill_mcp_locations(_skills_state()) == []

    def test_ignores_malformed_default_locations(self):
        entry = {"kind": mcp.SKILLS_MCP_KIND, "skill_locations": "not-a-list"}
        state = _skills_state([entry])

        assert mcp._skill_mcp_locations(state) == []
        assert mcp.skill_locations_for_client(entry, "claude") == []

    def test_per_client_scopes_are_independent(self):
        entry = mcp._build_skills_entry(
            WS,
            {"claude": ["common.schema", "claude.only"], "codex": ["common.schema"]},
            ["claude", "codex"],
        )

        assert mcp.skill_locations_for_client(entry, "claude") == [
            "common.schema",
            "claude.only",
        ]
        assert mcp.skill_locations_for_client(entry, "codex") == ["common.schema"]

    def test_legacy_flat_scope_mirrors_to_every_client(self):
        entry = {
            "kind": mcp.SKILLS_MCP_KIND,
            "skill_locations": ["a.b", "c.d"],
            "clients": ["claude", "codex"],
        }

        assert mcp.skill_locations_for_client(entry, "claude") == ["a.b", "c.d"]
        assert mcp.skill_locations_for_client(entry, "codex") == ["a.b", "c.d"]


class TestUnionLocations:
    def test_appends_new_after_existing(self):
        assert mcp._union_locations(["a.b"], ["c.d"]) == ["a.b", "c.d"]

    def test_drops_locations_already_present(self):
        assert mcp._union_locations(["a.b", "c.d"], ["c.d", "e.f"]) == ["a.b", "c.d", "e.f"]

    def test_empty_base_returns_new(self):
        assert mcp._union_locations([], ["a.b", "c.d"]) == ["a.b", "c.d"]

    def test_drops_duplicate_new_locations(self):
        assert mcp._union_locations(["a.b"], ["c.d", "c.d"]) == ["a.b", "c.d"]


class TestConfiguredSkillLocations:
    def test_unions_locations_across_targeted_clients(self):
        state = _skills_state(
            mcp._resolve_skills_mcp_servers(
                WS, ["claude", "codex"], {"claude": ["A.a", "B.b"], "codex": ["C.c"]}, []
            )
        )
        assert mcp.configured_skill_locations(state, ["claude", "codex"]) == {"A.a", "B.b", "C.c"}
        assert mcp.configured_skill_locations(state, ["claude"]) == {"A.a", "B.b"}

    def test_empty_when_nothing_configured(self):
        assert mcp.configured_skill_locations(_skills_state(), ["claude"]) == set()


class _FakePrompt:
    def __init__(self, result):
        self._result = result

    def ask(self):
        return self._result


def _skill_ref(securable, *, catalog="main", schema="default"):
    from ucode.skills_api import SkillRef

    return SkillRef(catalog=catalog, schema=schema, securable_name=securable, bundle_name=securable)


class TestSkillSchemaPicker:
    def test_choice_value_is_location_and_shows_count(self):
        choice = mcp._skill_schema_choice("main.default", 3, in_scope=False)
        assert choice.value == "main.default"
        assert "3 skills" in choice.title
        assert "already in skill MCP" not in choice.title

    def test_choice_singular_count_and_in_scope_flag(self):
        choice = mcp._skill_schema_choice("ml.prod", 1, in_scope=True)
        assert "1 skill" in choice.title and "1 skills" not in choice.title
        assert "already in skill MCP" in choice.title


class TestSkillsToolsDescription:
    def test_bare_route_names_utility_tools_only(self):
        assert mcp._skills_tools_description([]) == "UC skill utility tools"

    def test_scoped_names_utility_plus_skills_tools(self):
        assert mcp._skills_tools_description(["main.default"]) == (
            "UC skill utility tools + skills tools in schema main.default"
        )

    def test_multiple_schemas_joined_with_and(self):
        assert mcp._skills_tools_description(["a.b", "c.d", "e.f"]) == (
            "UC skill utility tools + skills tools in schema a.b, c.d and e.f"
        )


class TestAgentsShareOneScope:
    def test_true_when_scopes_match(self):
        assert mcp.agents_share_one_scope({"claude": ["a.b"], "codex": ["a.b"]}) is True

    def test_false_when_scopes_diverge(self):
        assert mcp.agents_share_one_scope({"claude": ["a.b"], "codex": ["c.d"]}) is False

    def test_true_with_no_configured_clients(self):
        assert mcp.agents_share_one_scope({}) is True


class TestPrintSkillsSummary:
    def _entry(self, locations):
        clients = ["claude", "codex"]
        return mcp._resolve_skills_mcp_servers(WS, clients, _by_client(clients, locations), [])[0]

    def test_reports_scoped_connection(self, capsys):
        mcp._print_skills_summary(self._entry(["main.default"]))
        assert _unwrap(capsys.readouterr().out) == (
            "✔ Skills MCP registered "
            "Server: databricks-skill-registry "
            f"URL: {WS}/ai-gateway/skills/?schema=main.default "
            "Configured: Claude Code, Codex "
            "Tools: UC skill utility tools + skills tools in schema main.default "
            "• Run `ug <agent>` to use the skills MCP. For existing sessions, "
            "restart the agent for the skills to take effect."
        )

    def test_reports_schemaless_connection(self, capsys):
        mcp._print_skills_summary(self._entry([]))
        assert _unwrap(capsys.readouterr().out) == (
            "✔ Skills MCP registered "
            "Server: databricks-skill-registry "
            f"URL: {WS}/ai-gateway/skills/ "
            "Configured: Claude Code, Codex "
            "Tools: UC skill utility tools "
            "• Run `ug <agent>` to use the skills MCP. For existing sessions, "
            "restart the agent for the skills to take effect."
        )


class TestRevertMcpConfigs:
    def test_removes_copilot_servers_from_its_user_config_and_the_legacy_side_file(self):
        user_config = mcp.copilot.copilot_mcp_config_path()
        user_config.parent.mkdir(parents=True, exist_ok=True)
        user_config.write_text(
            json.dumps({"mcpServers": {"github-mcp": {"type": "local"}, "mine": {"x": 1}}})
        )
        legacy = mcp.copilot.LEGACY_MCP_CONFIG_PATH
        legacy.write_text(json.dumps({"mcpServers": {"stale-ug": {"type": "local"}}}))

        result = mcp.revert_mcp_configs(
            {"mcp_servers": [{"name": "github-mcp", "clients": ["copilot"]}]}
        )

        assert result.removed == {"copilot": True}
        assert json.loads(user_config.read_text())["mcpServers"] == {"mine": {"x": 1}}
        assert not legacy.exists()


class TestResolveManagedMcpServers:
    @pytest.fixture(autouse=True)
    def _no_real_token_lookup(self, monkeypatch):
        monkeypatch.setattr(mcp, "get_databricks_token", lambda *a, **k: "tok")

    def test_empty_selector_returns_empty(self):
        assert mcp._resolve_managed_mcp_servers({}, WS, None, ["claude"]) == []

    @staticmethod
    def _fake_schema_listing(listings: dict[str, list[str]], discovered: list[str]):
        """A `_resolve_location_mcp_servers` stand-in that serves fixed per-schema listings."""

        def fake_loc(ws, profile, clients, location, original, services=None, **kwargs):
            assert original == [] and services is None
            # `sources` discovery must not accept a partial listing.
            assert kwargs.get("strict_listing") is True
            discovered.append(location)
            return [
                {"name": n.replace(".", "-"), "url": "u", "auth": "proxy", "clients": clients}
                for n in listings[location]
            ]

        return fake_loc

    @staticmethod
    def _two_page_listing_that_fails_on_page_two(monkeypatch):
        """Serve `system.ai` as page 1 (`system.ai.github`) then fail page 2 with HTTP 500."""
        import ucode.databricks as db_mod

        def fake_get(url, token, timeout=30, **kwargs):
            if "page_token" in url:
                return None, "HTTP 500 Internal Server Error"
            return {"mcp_services": [{"name": "system.ai.github"}], "next_page_token": "p2"}, None

        monkeypatch.setattr(db_mod, "_http_get_json", fake_get)

    # The deprecated single location keeps the lenient paging it always had: on a failed later
    # page it registers the pages it got. Only `sources` requires a complete listing.


class TestReconcileManagedMcpServers:
    def _wire(self, monkeypatch, *, state, configured, resolved, applied, saved, setup_calls):
        monkeypatch.setattr(mcp, "load_state", lambda: state)
        monkeypatch.setattr(mcp, "save_state", lambda s: saved.update(s))
        monkeypatch.setattr(mcp, "available_mcp_clients", lambda: ["claude", "codex"])
        monkeypatch.setattr(mcp, "configured_mcp_clients", lambda s, installed: list(configured))

        def fake_setup(s, section, **kw):
            setup_calls.append(kw.get("agents"))
            return WS, None, sorted(kw.get("agents"))

        monkeypatch.setattr(mcp, "setup_mcp_clients", fake_setup)
        monkeypatch.setattr(
            mcp,
            "_resolve_managed_mcp_servers",
            lambda selector, ws, profile, clients: [dict(s, clients=clients) for s in resolved],
        )
        monkeypatch.setattr(
            mcp,
            "apply_mcp_server_changes",
            lambda prev, working, clients, ws, profile, **kw: applied.update(
                prev=prev, working=working, clients=clients
            ),
        )

    def _wire_managed_file(
        self,
        monkeypatch,
        *,
        claude_eligible,
        codex_eligible,
        captured,
        claude_delivered=True,
        codex_delivered=True,
        published=False,
    ):
        monkeypatch.setattr(mcp, "published_agent_config_used", lambda: published)
        monkeypatch.setattr(mcp.claude, "read_managed_mcp_urls", lambda *_a: {})
        monkeypatch.setattr(mcp.codex, "read_managed_mcp_urls", lambda *_a: {})
        monkeypatch.setattr(
            mcp.claude, "managed_mcp_uses_managed_file", lambda ws, *, use_pat: claude_eligible
        )
        monkeypatch.setattr(mcp.codex, "managed_mcp_uses_managed_file", lambda: codex_eligible)
        monkeypatch.setattr(mcp, "workspace_supports_cimd", lambda ws: True)
        monkeypatch.setattr(mcp, "oauth_client_available", lambda ws, client_id: True)
        monkeypatch.setattr(mcp, "get_databricks_token", lambda *a, **k: "token")
        monkeypatch.setattr(mcp, "mcp_service_needs_connection_login", lambda *a, **k: True)

        def claude_reconcile(state, servers, *, also_registered=()):
            captured["claude"] = servers
            captured["claude_also_registered"] = sorted(also_registered)
            return claude_delivered

        def codex_reconcile(state, servers):
            captured["codex"] = servers
            return codex_delivered

        monkeypatch.setattr(mcp.claude, "reconcile_managed_mcp", claude_reconcile)
        monkeypatch.setattr(mcp.codex, "reconcile_managed_mcp", codex_reconcile)


class TestIsAppMcpServer:
    def test_app_host_is_an_app(self):
        assert mcp._is_app_mcp_server({"url": "https://myapp-1.databricksapps.com/mcp"}) is True

    def test_workspace_relative_shapes_are_not_apps(self):
        for url in (
            f"{WS}/api/2.0/mcp/sql",
            f"{WS}/api/2.0/mcp/external/jira",
            f"{WS}/api/2.0/mcp/genie/01ef",
            f"{WS}/api/2.0/mcp/vector-search/main/default",
            f"{WS}/api/2.0/mcp/functions/main/default",
            f"{WS}/ai-gateway/mcp-services/system.ai.dbsql",
        ):
            assert mcp._is_app_mcp_server({"url": url}) is False

    def test_non_string_url_is_not_an_app(self):
        assert mcp._is_app_mcp_server({}) is False


class TestV2McpSelectors:
    def test_is_v2_mcp_selector_recognizes_prefixes(self):
        assert mcp._is_v2_mcp_selector("vector-search:main.docs")
        assert mcp._is_v2_mcp_selector("uc-functions:main.tools")
        assert mcp._is_v2_mcp_selector("external:my-conn")
        assert mcp._is_v2_mcp_selector("genie-space:123")
        assert mcp._is_v2_mcp_selector("app:my-app")

    def test_is_v2_mcp_selector_rejects_mcp_service_names(self):
        assert not mcp._is_v2_mcp_selector("system.ai.github")
        assert not mcp._is_v2_mcp_selector("github")

    def _base_mocks(self, monkeypatch):
        monkeypatch.setattr(mcp, "load_state", lambda: {**CLAUDE_STATE})
        monkeypatch.setattr(mcp.shutil, "which", lambda binary: f"/usr/bin/{binary}")
        monkeypatch.setattr(mcp, "ensure_databricks_auth", lambda workspace, profile=None: None)
        monkeypatch.setattr(mcp, "available_mcp_clients", lambda: ["claude"])
        monkeypatch.setattr(mcp, "get_databricks_token", lambda workspace, profile=None: "tok")


class TestManagedServersAreNotReAdded:
    """`ug mcp add` must say so, and not duplicate, when managed config already provides a server."""

    def _stub_managed_files(self, monkeypatch, claude_urls=None, codex_urls=None):
        monkeypatch.setattr(
            mcp.claude, "read_managed_mcp_urls", lambda *_a: dict(claude_urls or {})
        )
        monkeypatch.setattr(mcp.codex, "read_managed_mcp_urls", lambda *_a: dict(codex_urls or {}))

    @pytest.mark.parametrize("additive", [True, False])
    def test_managed_service_is_read_only_in_the_picker(self, additive):
        # Managed services remain inspectable but cannot be added or removed.
        choice = mcp._mcp_service_choice(
            "system.ai.github", {"system-ai-github"}, additive, {"system-ai-github"}
        )
        assert choice.disabled == "Managed by workspace"
        assert choice.checked is False
        assert choice.status == "✓ Managed"

    def test_unmanaged_service_is_still_offered_as_an_add(self):
        choice = mcp._mcp_service_choice("system.ai.other", set(), True, {"system-ai-github"})
        assert choice is not None
        assert choice.disabled is None
        assert choice.value.startswith(mcp.MCP_ADD_PREFIX)

    def test_add_picker_shows_status_but_only_unconfigured_services_are_addable(self):
        # Status is visible for every service; configured and managed rows are read-only.
        choices = mcp.build_mcp_picker_choices(
            [],
            [],
            [],
            [{"name": "system-ai-slack", "url": f"{WS}/ai-gateway/mcp-services/system.ai.slack"}],
            available_mcp_service_names=[
                "system.ai.github",
                "system.ai.slack",
                "system.ai.web_search",
            ],
            additive=True,
            managed_names={"system-ai-github"},
        )
        titles = [c.title for c in choices]
        assert titles == [
            "system.ai.github",
            "system.ai.slack",
            "system.ai.web_search",
        ]
        assert [c.status for c in choices] == ["✓ Managed", "✓ Configured", "✗ Not configured"]
        assert [bool(c.disabled) for c in choices] == [True, True, False]
        assert all(not c.checked for c in choices)

    def test_replace_picker_keeps_managed_read_only_and_own_as_toggle(self):
        # Replace mode keeps managed rows read-only and ug's own rows removable.
        choices = mcp.build_mcp_picker_choices(
            [],
            [],
            [],
            [{"name": "system-ai-slack", "url": f"{WS}/ai-gateway/mcp-services/system.ai.slack"}],
            available_mcp_service_names=["system.ai.github", "system.ai.slack"],
            additive=False,
            managed_names={"system-ai-github"},
        )
        by_title = {c.title: c for c in choices}
        assert by_title["system.ai.github"].disabled == "Managed by workspace"
        assert by_title["system.ai.github"].checked is False
        assert by_title["system.ai.slack"].checked is True  # own: removable toggle

    def test_drop_managed_servers_reports_what_it_skipped(self, capsys):
        servers = [
            {"name": "system-ai-github", "url": "a", "clients": ["claude"]},
            {"name": "system-ai-web-search", "url": "b", "clients": ["claude"]},
        ]
        kept = mcp._drop_managed_servers(servers, {"system-ai-github"})

        assert [s["name"] for s in kept] == ["system-ai-web-search"]
        out = capsys.readouterr().out
        assert "managed configuration" in out
        assert "system-ai-github" in out


class TestDiscoverySkipsPermissionErrors:
    def test_discover_mcp_source_reraises_invalid_token(self):
        # A rejected token is a blocker, not a skippable source: it must propagate
        # (AIGTWY-4843) instead of being swallowed like a permission/transient error.
        def boom():
            raise mcp.AuthTokenError("token rejected")

        with pytest.raises(mcp.AuthTokenError, match="token rejected"):
            mcp._discover_mcp_source("MCP services", boom)


# Real-shaped `claude mcp list` output: `<name>: <cmd|url …> - <glyph> <status>`, health-probed.
CLAUDE_MCP_LIST = """Checking MCP server health…

github: dbexec repo run mcp start-single github - ✔ Connected
databricks: python3.10 /home/u/mcp/databricks_deploy.pex - ✘ Failed to connect — CONNECTION_CLOSED: Connection closed
approval-demo: https://host.databricksapps.com/mcp (HTTP) - ✘ Failed to connect — ENOTFOUND: getaddrinfo
web_search: /home/u/.cache/ucode mcp web-search - ✔ Connected
"""

# Real-shaped `codex mcp list` table: columns separated by 2+ spaces; Status is enabled/disabled.
CODEX_MCP_LIST = """Name             Command     Args                                 Env  Cwd  Status    Auth
accounts-admin   python3.10  /home/u/mcp/accounts_deploy.pex      -    -    enabled   Unsupported
chrome-devtools  npx         https://host/chrome.tgz --headless   -    -    disabled  Unsupported
github           dbexec      repo run mcp start-single github     -    -    enabled   Unsupported
"""


class TestParseMcpListOutput:
    def test_parses_claude_health_output(self):
        assert mcp.parse_mcp_list_output("claude", CLAUDE_MCP_LIST) == {
            "github": mcp.LIVE_CONNECTED,
            "databricks": mcp.LIVE_FAILED,
            "approval-demo": mcp.LIVE_FAILED,
            "web_search": mcp.LIVE_CONNECTED,
        }

    def test_claude_header_line_is_not_a_server(self):
        # The "Checking MCP server health…" header must not become a bogus entry.
        assert "Checking" not in mcp.parse_mcp_list_output("claude", CLAUDE_MCP_LIST)

    @pytest.mark.parametrize(
        "failure_detail",
        ["HTTP 404 Not Found", "sh: 1: my-bin: not found", 'no server named "x"'],
    )
    def test_one_servers_failure_detail_does_not_discard_the_listing(self, failure_detail):
        # One broken server must not hide the healthy ones, even when its failure detail
        # contains a phrase that also marks a "no servers configured" listing.
        output = (
            CLAUDE_MCP_LIST
            + f"broken: https://h/mcp (HTTP) - ✘ Failed to connect — {failure_detail}\n"
        )
        parsed = mcp.parse_mcp_list_output("claude", output)
        assert parsed["github"] == mcp.LIVE_CONNECTED
        assert parsed["web_search"] == mcp.LIVE_CONNECTED
        assert parsed["broken"] == mcp.LIVE_FAILED

    def test_no_servers_message_still_reads_as_empty(self):
        # A real "no servers" listing must still come back empty, including for codex, whose
        # table parser would otherwise read the message itself as a server name.
        for client in ("claude", "gemini", "codex"):
            assert mcp.parse_mcp_list_output(client, "No MCP servers configured.") == {}

    def test_parses_codex_enabled_disabled_table(self):
        assert mcp.parse_mcp_list_output("codex", CODEX_MCP_LIST) == {
            "accounts-admin": mcp.LIVE_ENABLED,
            "chrome-devtools": mcp.LIVE_DISABLED,
            "github": mcp.LIVE_ENABLED,
        }

    def test_parses_copilot_json_listing(self):
        output = json.dumps(
            {
                "mcpServers": {
                    "system-ai-github": {"type": "local", "source": "user", "enabled": True},
                    "paused": {"type": "local", "source": "user", "enabled": False},
                }
            }
        )
        assert mcp.parse_mcp_list_output("copilot", output) == {
            "system-ai-github": mcp.LIVE_ENABLED,
            "paused": mcp.LIVE_DISABLED,
        }

    def test_copilot_listing_followed_by_stderr_still_parses(self):
        output = json.dumps({"mcpServers": {"svc": {"enabled": True}}}) + "\nwarning: slow start\n"
        assert mcp.parse_mcp_list_output("copilot", output) == {"svc": mcp.LIVE_ENABLED}

    def test_unreadable_copilot_listing_returns_no_servers(self):
        assert mcp.parse_mcp_list_output("copilot", "error: something broke") == {}

    def test_empty_listing_returns_no_servers(self):
        assert mcp.parse_mcp_list_output("gemini", "No MCP servers configured.") == {}

    def test_colonless_glyph_shape_is_parsed_best_effort(self):
        parsed = mcp.parse_mcp_list_output(
            "gemini", "🟢 alpha - Ready (3 tools)\n🔴 beta - Disconnected\n"
        )
        assert parsed == {"alpha": mcp.LIVE_CONNECTED, "beta": mcp.LIVE_FAILED}

    def test_gemini_disabled_row_uses_server_name_without_status_symbol(self):
        # Gemini 0.44.1 prefixes disabled servers with ○ in untrusted folders.
        output = "Configured MCP servers:\n\n○ ug-audit: /missing (stdio) - Disabled\n"
        assert mcp.parse_mcp_list_output("gemini", output) == {"ug-audit": mcp.LIVE_DISABLED}

    def test_opencode_tree_rows_report_health_without_parsing_details(self):
        # OpenCode 1.18.31 uses the same tree layout as Kilo.
        output = (
            "┌  MCP Servers\n│\n●  ✗ ug-audit failed\n"
            "│      ENOENT: no such file or directory\n│      /missing\n└  1 server(s)\n"
        )
        assert mcp.parse_mcp_list_output("opencode", output) == {"ug-audit": mcp.LIVE_FAILED}

    def test_cursor_unapproved_server_is_not_reported_missing(self):
        output = "Loading MCPs…\nug-audit: not loaded (needs approval)\n"
        assert mcp.parse_mcp_list_output("cursor", output) == {"ug-audit": mcp.LIVE_NEEDS_APPROVAL}

    def test_health_glyph_wins_over_keyword_in_command(self):
        # A healthy server whose name/command contains "error" must not be misread as failed:
        # the ✔ glyph is authoritative.
        out = "error-mcp: /opt/error-runner start - ✔ Connected\n"
        assert mcp.parse_mcp_list_output("claude", out) == {"error-mcp": mcp.LIVE_CONNECTED}

    def test_keyword_fallback_used_when_no_glyph(self):
        assert mcp.parse_mcp_list_output("claude", "foo: bar - Failed to connect\n") == {
            "foo": mcp.LIVE_FAILED
        }

    def test_needs_authentication_is_its_own_state_not_unknown(self):
        # Claude prints an unauthenticated HTTP OAuth server as "! Needs authentication" (no ✔/✘
        # glyph, no fail/connected keyword). It must map to needs-auth, not the opaque `unknown`,
        # so `ug mcp list` tells the developer to sign in.
        out = (
            "system-ai-github: https://ws/ai-gateway/mcp-services/system.ai.github (HTTP) "
            "- ! Needs authentication\n"
        )
        assert mcp.parse_mcp_list_output("claude", out) == {"system-ai-github": mcp.LIVE_NEEDS_AUTH}

    def test_authentication_failure_glyph_stays_failed(self):
        # A hard ✘ failure whose message happens to mention authentication is still a failure.
        out = "svc: https://ws/x (HTTP) - ✘ Failed to connect — 401 authentication error\n"
        assert mcp.parse_mcp_list_output("claude", out) == {"svc": mcp.LIVE_FAILED}


class TestConfiguredMcpServersByName:
    """The shared enumeration used by both `ug mcp list` and `ug status`."""

    @pytest.fixture(autouse=True)
    def _no_managed_files(self, monkeypatch):
        # Default: no OS-managed-file servers, so state-only cases are deterministic.
        monkeypatch.setattr(mcp.claude, "read_managed_mcp_urls", lambda *_a: {})
        monkeypatch.setattr(mcp.codex, "read_managed_mcp_urls", lambda *_a: {})

    def _state(self):
        return {
            "mcp_servers": [
                {"name": "system-ai-github", "url": "u1", "clients": ["claude", "codex"]},
                {
                    "name": mcp.SKILLS_MCP_SERVER_NAME,
                    "kind": mcp.SKILLS_MCP_KIND,
                    "clients": ["claude"],
                },
            ],
            "managed_mcp_servers": [
                {"name": "system-ai-github", "url": "u1", "clients": ["cursor"]},
                {"name": "databricks-genie-abc", "url": "u2", "clients": ["claude"]},
            ],
        }

    def test_merges_by_name_and_unions_clients(self):
        by_name = mcp.configured_mcp_servers_by_name(self._state())
        assert set(by_name) == {"system-ai-github", "databricks-genie-abc"}
        gh = by_name["system-ai-github"]
        # Developer + workspace-managed entries unioned; managed flag sticks.
        assert gh["clients"] == ["claude", "codex", "cursor"]
        assert gh["managed"] is True

    def test_excludes_skills_connection(self):
        assert mcp.SKILLS_MCP_SERVER_NAME not in mcp.configured_mcp_servers_by_name(self._state())

    def test_agents_scope_drops_servers_with_no_in_scope_agent(self):
        by_name = mcp.configured_mcp_servers_by_name(self._state(), agents={"cursor"})
        # Only the github service has a cursor client; genie (claude-only) is dropped.
        assert set(by_name) == {"system-ai-github"}
        assert by_name["system-ai-github"]["clients"] == ["cursor"]


class TestSameHostWorkspaceSwitch:
    def test_entries_from_another_workspace_on_the_same_host_are_foreign(self):
        from ucode.mcp import _partition_mcp_entries_by_workspace

        entries = [{"name": "a", "url": "https://acme.cloud.databricks.com/api/2.0/mcp/x"}]
        assert _partition_mcp_entries_by_workspace(
            entries, "https://acme.cloud.databricks.com"
        ) == (
            entries,
            [],
        )
        assert _partition_mcp_entries_by_workspace(
            entries, "https://acme.cloud.databricks.com", same_host_switch=True
        ) == ([], entries)
