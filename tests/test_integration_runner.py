import io
from pathlib import Path

import pytest

from scripts import run_integration as runner


def windows_live_environment():
    return {"DATABRICKS_BEARER": "bearer"}


def test_isolated_runner_forwards_only_explicit_uia_diagnostic_settings():
    environment = {
        "PATH": "/bin",
        "UG_UIA_BASELINE_SAMPLE": "1",
        "UG_UIA_PROBE_ASSEMBLY": "C:/probe.dll",
        "UG_MODEL_LEDGER": "smart",
        "UG_INTEGRATION_OLD_CODEX_BIN_DIR": "/old/bin",
        "UG_INTEGRATION_NPM_CACHE": "/public-npm-cache",
        "NPM_CONFIG_CACHE": "/agent-installer-cache",
        "DATABRICKS_BEARER": "secret",
        "UNRELATED_SETTING": "private",
    }
    assert runner.isolated_base_environment(environment) == {
        "PATH": "/bin",
        "UG_UIA_BASELINE_SAMPLE": "1",
        "UG_UIA_PROBE_ASSEMBLY": "C:/probe.dll",
        "UG_MODEL_LEDGER": "smart",
        "UG_INTEGRATION_OLD_CODEX_BIN_DIR": "/old/bin",
        "UG_INTEGRATION_NPM_CACHE": "/public-npm-cache",
    }


def test_secrets_are_redacted_from_build_output():
    output = "failed for bearer-a with token-b and token-c"

    assert (
        runner.redact_secrets(output, ("bearer-a", "token-b", "token-c"))
        == "failed for <redacted> with <redacted> and <redacted>"
    )


def test_headless_only_selects_exact_nodes_for_requested_agents(tmp_path):
    assert runner.integration_test_targets(
        tmp_path,
        ["claude", "codex"],
        platform_name="nt",
        desktop_app=False,
        installation_only=False,
        headless_only=True,
    ) == [
        f"{tmp_path / 'test_ug_claude_headless.py'}::test_ug_claude_headless_prompt_argument",
        f"{tmp_path / 'test_ug_codex_headless.py'}::test_ug_codex_headless_prompt_argument",
    ]


def test_runner_excludes_advisory_cases_unless_selected():
    base = ["--claude-version", "2.1.290"]
    plain = {
        "UCODE_TEST_WORKSPACE": "https://example.invalid",
        "DATABRICKS_BEARER": "bearer",
    }
    # Lane markers and the -m-less default gain the exclusion; no env is involved.
    args = runner.arguments(base + ["--", "-m", "live and claude"], environment=plain)
    assert args.pytest_args == ["-m", "live and claude and not advisory"]
    args = runner.arguments(base, environment=plain)
    assert args.pytest_args == ["-m", "live and not advisory"]
    # The installation composition keeps its grouping.
    args = runner.arguments(
        base + ["--installation-only", "--", "-m", "installation"], environment=plain
    )
    assert args.pytest_args == ["-m", "installation and (installation) and not advisory"]
    # An expression that names the marker — whole words only — selects as-is.
    args = runner.arguments(base + ["--", "-m", "live and claude and advisory"], environment=plain)
    assert args.pytest_args == ["-m", "live and claude and advisory"]
    args = runner.arguments(base + ["--", "-m", "advisory"], environment=plain)
    assert args.pytest_args == ["-m", "advisory"]
    args = runner.arguments(
        base + ["--", "-m", "live and claude and not advisory"], environment=plain
    )
    assert args.pytest_args == ["-m", "live and claude and not advisory"]
    # Marker-like names do not count as selecting it.
    args = runner.arguments(
        base + ["--", "-m", "live and claude and advisory_x"], environment=plain
    )
    assert args.pytest_args == ["-m", "live and claude and advisory_x and not advisory"]
    # A top-level `or` is grouped so the exclusion covers the whole expression.
    args = runner.arguments(base + ["--", "-m", "live or smoke"], environment=plain)
    assert args.pytest_args == ["-m", "(live or smoke) and not advisory"]
    # harness-latest names the marker to keep the quarantined toggles.
    args = runner.arguments(
        base + ["--", "-m", "harness_latest and (managed_fixture or advisory)"], environment=plain
    )
    assert args.pytest_args == ["-m", "harness_latest and (managed_fixture or advisory)"]


def test_copilot_headless_target_and_exact_version(tmp_path):
    assert runner.integration_test_targets(
        tmp_path,
        ["copilot"],
        platform_name="posix",
        desktop_app=False,
        installation_only=False,
        headless_only=True,
    ) == [
        f"{tmp_path / 'test_ug_copilot_headless.py'}::test_ug_copilot_headless_completes_file_task"
    ]
    args = runner.arguments(["--copilot-version", "1.0.91", "--installation-only"], environment={})
    assert args.copilot_version == "1.0.91"


def test_antigravity_build_selects_its_headless_node_and_version(tmp_path):
    assert runner.integration_test_targets(
        tmp_path,
        ["antigravity"],
        platform_name="posix",
        desktop_app=False,
        installation_only=False,
        headless_only=True,
    ) == [
        f"{tmp_path / 'test_ug_antigravity_headless.py'}"
        "::test_ug_antigravity_headless_completes_file_task"
    ]
    args = runner.arguments(
        ["--antigravity-build", "1.4.9-4962164969177088", "--installation-only"], environment={}
    )
    assert args.antigravity_build == "1.4.9-4962164969177088"
    assert args.antigravity_version == "1.4.9"


@pytest.mark.parametrize("build", ["1.4.9", "latest", "1.4.9-abc", "v1.4.9-1"])
def test_antigravity_build_must_be_exact(build):
    with pytest.raises(SystemExit):
        runner.arguments(["--antigravity-build", build, "--installation-only"], environment={})


@pytest.mark.parametrize(
    ("system", "machine", "path"),
    [
        ("linux", "x86_64", "linux-x64/cli_linux_x64.tar.gz"),
        ("linux", "aarch64", "linux-arm/cli_linux_arm64.tar.gz"),
        ("darwin", "arm64", "darwin-arm/cli_mac_arm64.tar.gz"),
    ],
)
def test_antigravity_archive_url_matches_googles_release_layout(system, machine, path):
    # Captured from the release manifests for 1.4.9.
    assert runner.antigravity_archive_url("1.4.9-4962164969177088", system, machine) == (
        "https://storage.googleapis.com/antigravity-public/antigravity-cli/"
        f"1.4.9-4962164969177088/{path}"
    )


def _serve(monkeypatch, payload):

    monkeypatch.setattr(runner.urllib.request, "urlopen", lambda url, timeout: io.BytesIO(payload))
    monkeypatch.setattr(runner.sys, "platform", "linux")
    monkeypatch.setattr(runner.platform, "machine", lambda: "x86_64")


def test_antigravity_unpinned_build_needs_an_explicit_sha512():
    with pytest.raises(RuntimeError, match="--antigravity-sha512"):
        runner.antigravity_expected_sha512("1.5.0-1", "linux", "x86_64")
    assert runner.antigravity_expected_sha512("1.5.0-1", "linux", "x86_64", "AB" * 64) == (
        "ab" * 64
    )


def test_antigravity_has_no_windows_build():
    with pytest.raises(RuntimeError, match="No Antigravity CLI build"):
        runner.antigravity_archive_url("1.4.9-4962164969177088", "win32", "AMD64")


def test_vscode_version_is_exact_and_needs_a_pinned_copilot(capsys):
    args = runner.arguments(
        ["--copilot-version", "1.0.91", "--vscode-version", "1.144.0", "--installation-only"],
        environment={},
    )
    assert args.vscode_version == "1.144.0"
    for version in ("1.144", "latest", "v1.144.0", "1.144.0-insider"):
        with pytest.raises(SystemExit):
            runner.arguments(
                ["--copilot-version", "1.0.91", "--vscode-version", version, "--installation-only"],
                environment={},
            )
    capsys.readouterr()
    with pytest.raises(SystemExit):
        runner.arguments(["--vscode-version", "1.144.0", "--installation-only"], environment={})
    assert "--vscode-version requires --copilot-version" in capsys.readouterr().err


def test_vscode_has_no_headless_journey():
    with pytest.raises(SystemExit):
        runner.arguments(
            ["--copilot-version", "1.0.91", "--vscode-version", "1.144.0", "--headless-only"],
            environment={"DATABRICKS_BEARER": "bearer", "UCODE_TEST_WORKSPACE": "https://x"},
        )


def test_vscode_archive_url_matches_the_update_service_layout():
    assert runner.vscode_archive_url("1.144.0", "linux", "x86_64") == (
        "https://update.code.visualstudio.com/1.144.0/linux-x64/stable"
    )
    assert runner.vscode_archive_url("1.144.0", "win32", "AMD64") == (
        "https://update.code.visualstudio.com/1.144.0/win32-x64-archive/stable"
    )
    for system, machine in (("darwin", "arm64"), ("linux", "aarch64")):
        with pytest.raises(RuntimeError, match="No pinned VS Code archive"):
            runner.vscode_archive_url("1.144.0", system, machine)


def test_vscode_unpinned_version_needs_an_explicit_sha256():
    with pytest.raises(RuntimeError, match="--vscode-sha256"):
        runner.vscode_expected_sha256("1.145.0", "linux", "x86_64")
    assert runner.vscode_expected_sha256("1.145.0", "linux", "x86_64", "AB" * 32) == "ab" * 32


def test_vscode_version_output_is_its_first_line():
    assert runner.agent_version_output("vscode", "1.144.0\n2c33b50b\nx64\n") == "1.144.0"


def test_bedrock_defaults_use_service_credential_fixtures_and_frontier_models():
    args = runner.arguments(["--claude-version", "2.1.290", "--installation-only"], environment={})

    assert args.claude_bedrock_provider == "main.ucode.ci_bedrock_runtime_svc_cred_filtered_models"
    assert (
        args.claude_bedrock_allow_all_provider
        == "main.ucode.ci_bedrock_runtime_svc_cred_all_models"
    )
    assert args.claude_bedrock_allow_all_model == "us.anthropic.claude-sonnet-5-5"
    assert args.claude_bedrock_mantle_provider == "main.ucode.ci_bedrock_mantle_svc_cred_claude"
    assert args.claude_bedrock_mantle_model == "anthropic.claude-opus-5-5"
    assert (
        args.codex_bedrock_runtime_provider == "main.ucode.ci_bedrock_runtime_svc_cred_all_models"
    )
    assert args.codex_bedrock_runtime_model == "us.openai.gpt-5.6-terra"
    assert args.codex_bedrock_mantle_provider == "main.ucode.ci_bedrock_mantle_svc_cred_gpt"
    assert args.codex_bedrock_mantle_model == "openai.gpt-5.6-terra"


def test_copilot_version_output_matches_the_pinned_version():
    output = "GitHub Copilot CLI 1.0.91.\nRun 'copilot update' to check for updates.\n"
    assert runner.agent_version_output("copilot", output) == "GitHub Copilot CLI 1.0.91"
    assert runner.agent_version_output("codex", "codex-cli 0.154.0") == "codex-cli 0.154.0"


def test_desktop_app_flag_keeps_its_old_macos_name():
    # /integration-test runs the default branch's workflow, which may still pass the old name.
    for flag in ("--desktop-app", "--macos-desktop"):
        argv = ["--codex-version", "0.154.0", flag, "--workspace", "https://example.test"]
        assert runner.arguments(argv, environment=windows_live_environment()).desktop_app


def test_live_runs_select_every_module_except_unsupported_and_desktop_ones(tmp_path):
    (tmp_path / "test_headless.py").write_text("import json\n")
    (tmp_path / "test_tui.py").write_text("from utils.terminal import AgentTerminal\n")
    (tmp_path / "test_ug_claude_tracing.py").write_text("import json\n")
    (tmp_path / "test_ug_codex_desktop_macos.py").write_text("import json\n")
    (tmp_path / "test_ug_codex_desktop_windows.py").write_text("import json\n")

    assert runner.integration_test_targets(
        tmp_path,
        ["claude"],
        platform_name="nt",
        desktop_app=False,
        installation_only=False,
        headless_only=False,
    ) == [
        str(tmp_path / "test_headless.py"),
        str(tmp_path / "test_tui.py"),
        *(f"--deselect={node}" for node in sorted(runner.WINDOWS_UNSUPPORTED_NODES)),
    ]
    assert runner.integration_test_targets(
        tmp_path,
        ["claude"],
        platform_name="posix",
        desktop_app=False,
        installation_only=False,
        headless_only=False,
    ) == [
        str(tmp_path),
        f"--ignore={tmp_path / 'test_ug_codex_desktop_macos.py'}",
        f"--ignore={tmp_path / 'test_ug_codex_desktop_windows.py'}",
    ]
    assert runner.integration_test_targets(
        tmp_path,
        ["codex"],
        platform_name="posix",
        desktop_app=True,
        installation_only=False,
        headless_only=False,
    ) == [str(tmp_path)]
    # The desktop job's marker then picks this platform's journey.
    assert runner.integration_test_targets(
        tmp_path,
        ["codex"],
        platform_name="nt",
        desktop_app=True,
        installation_only=False,
        headless_only=False,
    ) == [
        str(tmp_path / "test_headless.py"),
        str(tmp_path / "test_tui.py"),
        str(tmp_path / "test_ug_codex_desktop_macos.py"),
        str(tmp_path / "test_ug_codex_desktop_windows.py"),
        *(f"--deselect={node}" for node in sorted(runner.WINDOWS_UNSUPPORTED_NODES)),
    ]


def test_headless_only_is_mutually_exclusive_with_installation_only():
    with pytest.raises(SystemExit):
        runner.arguments(
            [
                "--claude-version",
                "2.1.268",
                "--installation-only",
                "--headless-only",
            ],
            platform_name="nt",
            environment={},
        )


@pytest.mark.parametrize(
    ("arguments", "environment"),
    [
        (["--headless-only"], windows_live_environment()),
        (["--headless-only", "--workspace", "https://example.test"], {}),
    ],
)
def test_headless_only_requires_live_workspace_and_auth(arguments, environment):
    with pytest.raises(SystemExit):
        runner.arguments(
            ["--claude-version", "2.1.268", *arguments],
            platform_name="nt",
            environment=environment,
        )


def test_headless_only_is_allowed_on_windows_with_live_workspace_and_auth():
    args = runner.arguments(
        [
            "--claude-version",
            "2.1.268",
            "--headless-only",
            "--workspace",
            "https://example.test",
        ],
        platform_name="nt",
        environment=windows_live_environment(),
    )

    assert args.headless_only is True
    assert args.installation_only is False
    assert args.pytest_args == ["-m", "live and not advisory"]


def test_windows_policy_paths_match_pinned_agent_locations():
    paths = runner.managed_policy_paths(
        ["claude", "codex"],
        {"PROGRAMDATA": "C:/ProgramData", "PROGRAMFILES": "C:/Program Files"},
        platform_name="nt",
        system_platform="win32",
    )

    assert paths == (
        Path("C:/ProgramData/UnityGateway/managed-settings.json"),
        Path("C:/ProgramData/OpenAI/Codex/requirements.toml"),
        Path("C:/ProgramData/OpenAI/Codex/config.toml"),
        Path("C:/Program Files/ClaudeCode/managed-settings.json"),
    )


@pytest.mark.parametrize(
    ("system_platform", "claude_path"),
    [
        ("linux", "/etc/claude-code/managed-settings.json"),
        ("darwin", "/Library/Application Support/ClaudeCode/managed-settings.json"),
    ],
)
def test_posix_policy_paths_include_the_installed_workspace_policy(system_platform, claude_path):
    paths = runner.managed_policy_paths(
        ["claude", "codex"], {}, platform_name="posix", system_platform=system_platform
    )

    assert paths == (
        Path("/etc/unitygateway/managed-settings.json"),
        Path("/etc/codex/managed_config.toml"),
        Path("/etc/codex/requirements.toml"),
        Path(claude_path),
    )


def test_windows_policy_preflight_fails_closed_without_required_roots():
    with pytest.raises(RuntimeError, match="PROGRAMDATA"):
        runner.managed_policy_paths(["codex"], {}, platform_name="nt", system_platform="win32")
