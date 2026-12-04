# MDM / JAMF deployment for Unity Gateway

MDM deployment runs `ug configure` as root on each machine.

| Platform | Provision | Uninstall | Setup guide |
| --- | --- | --- | --- |
| macOS | `macos-provision.sh` | `macos-uninstall.sh` | [macos-setup.md](macos-setup.md) |
| Windows | — | `windows-uninstall.ps1` | — |

A Linux MDM script and a Windows provisioning script will follow.

On macOS, `macos-provision.sh` is an MDM policy script (written for JAMF), run as root on each
machine. It installs `ug` (with its own Python), the Databricks CLI, Claude Code and Codex under
`/usr/local`, where every user can run them, then runs `ug configure` as root, which installs the
workspace policy at `/etc/unitygateway/managed-settings.json`. It also adds `claude` and `codex`
aliases (for `UG_SKIP_OS_SETTINGS=1 ug claude` / `ug codex`) to `/etc/zshrc` and `/etc/bashrc`, so
developers launch with `claude` or `codex` in a new terminal: no sudo, and inference uses their own
OAuth.

When the workspace publishes an agent configuration, the script's `ug configure --global` run is a
managed run: it rebuilds each supported agent's machine-wide files from the configuration,
including the admin's native settings. Developers then launch their agents through `ug` with no
extra variable. See
[Admin-managed agent settings reference](../../docs/admin-managed-settings-reference.md).

The script authenticates `ug configure` with a short-lived token for a service principal whose
client id and secret come in as policy parameters; neither the credentials nor the token are
written to disk. See [macos-setup.md](macos-setup.md) for the full setup.

## Uninstall

The standalone uninstall scripts work for both MDM-provisioned and local installations. If the
device is managed by an MDM provisioning policy, remove it from that policy's scope first so a later
check-in does not reinstall `ug`. Run as root on macOS or as Administrator/SYSTEM on Windows.
Preview the operation first:

```bash
sudo ./macos-uninstall.sh --dry-run --all-users
sudo ./macos-uninstall.sh --all-users
```

```powershell
.\windows-uninstall.ps1 -DryRun -AllUsers
.\windows-uninstall.ps1 -AllUsers
```

By default the scripts run `ug revert`, sweep ug-owned files and the Codex telemetry service, remove
`ug` and legacy `ucode`, and leave companion tools installed. macOS reverts each selected user and
also runs a separate root revert. Windows reverts the elevated account and the machine; other selected
profiles are swept directly. Direct cleanup cannot surgically remove ug entries in shared user
settings: check those settings when revert was skipped or failed, or when cleaning other Windows
profiles. User-installed tools or extensions for other Windows profiles may also need separate cleanup.

If `ug` is missing or revert fails, the scripts fall back to direct cleanup. **Fallback deletes the
whole shared managed Claude and Codex settings files**, which may include non-ug settings; back them
up before uninstalling if needed. `--skip-revert` / `-SkipRevert` likewise bypasses restoration and
deletes those managed files. `ug revert` can preserve and restore settings from its backups, but the
subsequent sweep removes the remaining ug-specific files and state, including backups.

| macOS option | Windows parameter | Effect |
| --- | --- | --- |
| `--dry-run` | `-DryRun` | Preview without executing changes. A failed revert may add fallback deletions. |
| `--user NAME` (repeatable) | `-User NAME[,NAME...]` | Select user profiles. |
| `--all-users` | `-AllUsers` | Select all real local user profiles. |
| `--purge-agent-settings` | `-PurgeAgentSettings` | Delete the listed agent settings, including personal settings, skills and MCP configs, for selected users and all listed machine-managed settings. |
| `--skip-revert` | `-SkipRevert` | Do not run `ug revert`. |
| `--remove-mdm-tools` | `-RemoveMdmTools` | Also remove MDM companion tools; on macOS, shared binaries are removed only when linked into the MDM prefix. |
| `--help`, `-h` | — | Show macOS usage. |
| — | `-Prefix PATH` | Override the Windows installation prefix (default `%ProgramW6432%\UnityGateway`). |

Without user selection, macOS uses `SUDO_USER` or the console user; Windows uses the elevated user,
or interactive users with Explorer sessions when running as SYSTEM. If no users are found, the
scripts warn and clean only machine-wide files. `--user` and `--all-users` (or their Windows
counterparts) are mutually exclusive. Jamf passes its three standard arguments before any macOS script
options; unlike provisioning, the uninstall script needs no credentials or workspace parameters.

Purge removes Claude Code settings and skills, Claude-3p data, Codex configs, Copilot MCP configs,
Gemini/Antigravity configs, Cursor MCP config, shared agent skills, and the Unity Gateway VS Code
extension for selected users. It does not remove other agent applications. `--remove-mdm-tools` on
macOS leaves standalone binaries whose provenance cannot be established; remove those manually only
after confirming ownership. Windows leaves shared Git and execution policy unchanged.
