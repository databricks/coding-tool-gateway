# Deploy the Unity Gateway Daemon on macOS with Jamf Pro (Prototype)

This guide deploys the standalone Unity Gateway daemon on managed Macs using **one Jamf Pro script and one required parameter** (your workspace URL). No Service Principal client ID or secret is ever stored in Jamf or passed on the command line.

## How it works

1. Jamf Pro runs `macos-daemon-install.sh` once as `root` with Parameter 4 set to your workspace URL.
2. The script creates a non-login `_ugwriter` system account (disabled password, `/usr/bin/false`) with narrow ACLs on the agent policy directories (including nested Claude Code `ucode-plugins` subdirectories), writes a root-only `/private/etc/unitygateway-daemon/daemon.json`, installs `com.databricks.ugwriter` (`LaunchDaemon`, runs as `_ugwriter`) and `com.databricks.ugagent` (`LaunchAgent`, runs as the logged-in user), and drops secret-free pre-login baselines for Claude Code and Codex.
3. When the developer signs in to macOS, the LaunchAgent prompts Databricks OAuth in their browser (reusing `~/.databricks/token-cache.json`, so one sign-in covers both config refresh and `ug` agent launches) and sends a short-lived access token over `/private/var/run/unitygateway/writer.sock`.
4. The `_ugwriter` daemon verifies the user's identity via SCIM `Me` (rejecting Service Principals), fetches their resolved Coding Agent Configuration directly from Unity Gateway, and updates the managed Claude Code and Codex files automatically.

> **Prototype scope note:** This prototype refreshes Claude Code (including `ucode-plugins` hooks) and Codex automatically. Automated Claude Desktop plist rendering is a follow-up (the installer leaves Claude Desktop untouched until wired into the daemon plan builder).

## Prerequisites

- Apple Command Line Tools (`git`) installed on target Macs (required when installing `unity-gateway` from git).
- For production security hardening, pre-install `uv` and the Databricks CLI via your organization's signed Jamf `.pkg` policies (the script skips remote downloads when those binaries already exist) and pin Parameter 7 to a reviewed release tag or commit SHA.

## Jamf Pro Setup (3 steps)

### 1. Upload the script

1. In Jamf Pro, go to **Settings > Computer Management > Scripts > New**.
2. Name it `Unity Gateway Daemon Install` and paste `scripts/mdm/macos-daemon-install.sh`.
3. Under **Options**, label the script parameters:
   - **Parameter 4:** `Workspace URL` (required, e.g. `https://dbc-xxxx.cloud.databricks.com`)
   - **Parameter 5:** `Agents` (optional, default `claude,codex`)
   - **Parameter 6:** `Expected User Email` (optional, leave blank to allow any user in the workspace)
   - **Parameter 7:** `Unity Gateway Git Ref` (optional, pin to a release tag or commit SHA)
   - **Parameter 8:** `Bind First User` (optional, `true` or `false`, default `false`)

### 2. Create the policy

1. Go to **Computers > Policies > New**.
2. Set **Trigger** to **Enrollment Complete** and **Recurring Check-in**, and **Execution Frequency** to **Once per computer** (re-run or flush policy logs whenever you want to upgrade `ug` or change the workspace URL).
3. Under **Scripts**, add `Unity Gateway Daemon Install` and fill in **Parameter 4** with your workspace URL. Leave Parameters 5–8 blank unless you need overrides.
4. Scope to a pilot Mac group first, then save.

### 3. Verify on a Mac

```bash
# Check the LaunchDaemon is running as _ugwriter
sudo launchctl print system/com.databricks.ugwriter | head -25

# Check non-secret sync status as the logged-in user
/usr/local/unity-gateway/tools/unity-gateway/bin/python -I -m ucode.daemon.agent --status
```

## Security Pre-Flight Summary (for InfoSec Review)

- **No shared secrets:** Zero Service Principal credentials in Jamf policies, logs, or process lists.
- **Runtime privilege:** Runs as dedicated non-login `_ugwriter` account (`Password='*'`, `AuthenticationAuthority=';Disabled;'`, `UserShell=/usr/bin/false`, `NFSHomeDirectory=/var/empty`), never as `root` after installation.
- **Isolated admin config:** `/private/etc/unitygateway-daemon/daemon.json` sits in its own root-only directory with no `_ugwriter` ACL, so the daemon cannot modify, unlink, or replace its own configuration.
- **Exact `_ugwriter` write targets:**
  - `/Library/Application Support/ClaudeCode/managed-settings.json` and nested `ucode-plugins/` subdirectories
  - `/private/etc/codex/requirements.toml`, `config.toml`, `managed_config.toml`, `ug-model-catalog.json`
  - `/private/etc/unitygateway/managed-settings.json`, `agents-state.json`
  - `/private/var/run/unitygateway/writer.sock` (IPC socket)
  - `/Library/Application Support/UnityGateway/writer-state.json` (non-secret status and optional `bound_user`)
  - `/Library/Logs/UnityGateway/` (daemon logs; never logs tokens)
- **IPC boundary:** Only accepts `refresh(access_token)`, `status()`, and `sign_out()`. Both client and server verify kernel peer UIDs (`LOCAL_PEERCRED`). Never reads files under `/Users`.
- **Outbound network:** HTTPS (443) to the admin-configured Databricks workspace URL (plus any MCP or model endpoints referenced by the admin's published configuration).
- **Clean uninstall / machine reassignment:**
  - Uninstall daemon, plists, ACLs, and `_ugwriter` account (keeps `ug`/CLI binaries and managed policy files): `sudo ./scripts/mdm/macos-daemon-uninstall.sh`
  - Uninstall and remove managed policy files too: `sudo ./scripts/mdm/macos-daemon-uninstall.sh --purge-policies`
  - Clear bound user and restore pre-login baselines before reassigning a laptop: `sudo ./scripts/mdm/macos-daemon-uninstall.sh --reset-user`
