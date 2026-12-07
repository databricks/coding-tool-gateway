#!/bin/bash
#
# macOS standalone MDM daemon installer for Unity Gateway (Jamf Pro ready).
#
# Installs:
#   1. Shared Unity Gateway (`ug`) + Databricks CLI under /usr/local/unity-gateway
#   2. Non-login service account `_ugwriter` (disabled password, /usr/bin/false)
#      with narrow directory ACLs on all managed policy dirs (including nested
#      Claude Code `ucode-plugins` subdirectories)
#   3. Root-only `/private/etc/unitygateway-daemon/daemon.json` (NO _ugwriter ACL)
#   4. LaunchDaemon `com.databricks.ugwriter` (privileged config writer)
#   5. LaunchAgent  `com.databricks.ugagent`  (per-user OAuth sign-in & refresh)
#   6. Secret-free pre-login baselines for Claude Code and Codex (zero SP secrets!)
#
# Jamf Pro parameters ($1-$3 are reserved by Jamf):
#   $4  Databricks workspace URL (REQUIRED), e.g. https://dbc-xxxx.cloud.databricks.com
#   $5  Optional comma-separated agents (default: claude,codex)
#   $6  Optional expected Databricks user email (default: blank = any workspace user)
#   $7  Optional pinned unity-gateway git ref / tag / commit SHA (default: main)
#   $8  Optional bind_first_user ("true" or "false", default: false)
#
# Supply-chain note: for production rollouts, pre-install `uv`, `databricks` CLI,
# and Command Line Tools via your organization's signed Jamf .pkg policies (this
# script skips downloading any tool already present in /usr/local/bin) and pin $7
# to a reviewed release tag or commit SHA.
#
# Idempotent: safe to re-run from Jamf to update the workspace URL or upgrade ug.
# Contains ZERO Service Principal secrets.

set -euo pipefail
umask 022

export HOME=/var/root
export PATH=/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin

if [ "$(id -u)" -ne 0 ]; then
  echo "macos-daemon-install.sh must be run as root (via Jamf Pro or sudo)." >&2
  exit 1
fi

WORKSPACE="${4:-}"
AGENTS="${5:-claude,codex}"
EXPECTED_USER="${6:-}"
UG_REF="${7:-main}"
[ -z "${UG_REF}" ] && UG_REF="main"
BIND_FIRST_USER="${8:-false}"

if [ -z "${WORKSPACE}" ]; then
  echo "Usage: macos-daemon-install.sh '' '' '' <https://workspace-url> [agents] [expected_user] [ug_ref] [bind_first_user]" >&2
  exit 2
fi

stop() {
  echo "UG daemon install stopped: $*" >&2
  exit 1
}

refuse_symlink() {
  if [ -L "$1" ]; then
    stop "Refusing symlink at protected path: $1"
  fi
}

# Validate git ref before passing to uv (no fragments, URLs, or path traversal).
if [[ ! "${UG_REF}" =~ ^[A-Za-z0-9][A-Za-z0-9._/-]*$ ]] || [[ "${UG_REF}" == *".."* ]]; then
  stop "Invalid unity-gateway git ref in Parameter 7: ${UG_REF}"
fi

PREFIX="/usr/local/unity-gateway"
UG_REPO="https://github.com/databricks/unity-gateway"
UV_URL="https://astral.sh/uv/install.sh"
CLI_URL="https://raw.githubusercontent.com/databricks/setup-cli/main/install.sh"

WRITER_USER="_ugwriter"
WRITER_LABEL="com.databricks.ugwriter"
AGENT_LABEL="com.databricks.ugagent"
WRITER_PLIST="/Library/LaunchDaemons/${WRITER_LABEL}.plist"
AGENT_PLIST="/Library/LaunchAgents/${AGENT_LABEL}.plist"

# daemon.json lives in its OWN root-only directory with ZERO _ugwriter ACL.
DAEMON_CONFIG_DIR="/private/etc/unitygateway-daemon"
DAEMON_CONFIG_FILE="${DAEMON_CONFIG_DIR}/daemon.json"
LOG_DIR="/Library/Logs/UnityGateway"
CLAUDE_DIR="/Library/Application Support/ClaudeCode"
CODEX_DIR="/private/etc/codex"

# 1. Install shared uv, unity-gateway, and Databricks CLI under root-owned paths.
#    Pre-stage uv, databricks, and Command Line Tools via signed Jamf packages to
#    avoid running remote install scripts at runtime.
export UV_TOOL_DIR="${PREFIX}/tools"
export UV_TOOL_BIN_DIR="/usr/local/bin"
export UV_PYTHON_INSTALL_DIR="${PREFIX}/python"
export UV_PYTHON_PREFERENCE="only-managed"

install -d -o root -g wheel -m 0755 /usr/local/bin "${PREFIX}"

if ! /usr/bin/xcode-select -p >/dev/null 2>&1; then
  stop "Apple Command Line Tools (git) are required before installing unity-gateway from git."
fi

if [ ! -x /usr/local/bin/uv ]; then
  /usr/bin/curl -LsSf "${UV_URL}" \
    | env UV_INSTALL_DIR=/usr/local/bin UV_NO_MODIFY_PATH=1 /bin/sh
fi

/usr/local/bin/uv tool install --force "git+${UG_REPO}@${UG_REF}"

if [ ! -x /usr/local/bin/databricks ] && [ ! -x /opt/homebrew/bin/databricks ]; then
  /usr/bin/curl -fsSL "${CLI_URL}" | /bin/sh
fi

UG_PYTHON="${UV_TOOL_DIR}/unity-gateway/bin/python"
if [ ! -x "${UG_PYTHON}" ]; then
  stop "Expected shared Python binary at ${UG_PYTHON}"
fi
chown -R root:wheel "${PREFIX}"
chmod -R a+rX,go-w "${PREFIX}"

# 2. Provision the non-login `_ugwriter` system account idempotently (password disabled).
create_service_account() {
  if id "${WRITER_USER}" >/dev/null 2>&1; then
    /usr/bin/dscl . -create "/Users/${WRITER_USER}" Password '*'
    /usr/bin/dscl . -create "/Users/${WRITER_USER}" UserShell /usr/bin/false
    return 0
  fi

  local candidate_id=""
  local i
  for i in $(/usr/bin/seq 350 499); do
    if ! /usr/bin/dscl . -search /Users UniqueID "$i" | /usr/bin/grep -q UniqueID \
       && ! /usr/bin/dscl . -search /Groups PrimaryGroupID "$i" | /usr/bin/grep -q PrimaryGroupID; then
      candidate_id="$i"
      break
    fi
  done
  if [ -z "${candidate_id}" ]; then
    stop "Could not find an unused system UID/GID in 350-499 for ${WRITER_USER}"
  fi

  /usr/bin/dscl . -create "/Groups/${WRITER_USER}"
  /usr/bin/dscl . -create "/Groups/${WRITER_USER}" PrimaryGroupID "${candidate_id}"
  /usr/bin/dscl . -create "/Groups/${WRITER_USER}" RealName "Unity Gateway Writer Daemon"

  /usr/bin/dscl . -create "/Users/${WRITER_USER}"
  /usr/bin/dscl . -create "/Users/${WRITER_USER}" UniqueID "${candidate_id}"
  /usr/bin/dscl . -create "/Users/${WRITER_USER}" PrimaryGroupID "${candidate_id}"
  /usr/bin/dscl . -create "/Users/${WRITER_USER}" Password '*'
  /usr/bin/dscl . -create "/Users/${WRITER_USER}" AuthenticationAuthority ';Disabled;'
  /usr/bin/dscl . -create "/Users/${WRITER_USER}" UserShell /usr/bin/false
  /usr/bin/dscl . -create "/Users/${WRITER_USER}" NFSHomeDirectory /var/empty
  /usr/bin/dscl . -create "/Users/${WRITER_USER}" RealName "Unity Gateway Writer Daemon"
  /usr/bin/dscl . -create "/Users/${WRITER_USER}" IsHidden 1
}

create_service_account

# 3. Render validated daemon.json, plists, baselines, and canonical policy_dirs.txt.
TMP_STAGE="$(/usr/bin/mktemp -d /private/tmp/ug-daemon-stage.XXXXXX)"
trap 'rm -rf "${TMP_STAGE}"' EXIT
chmod 0700 "${TMP_STAGE}"

"${UG_PYTHON}" -I -m ucode.daemon.macos_install \
  --out-dir "${TMP_STAGE}" \
  --workspace "${WORKSPACE}" \
  --python "${UG_PYTHON}" \
  --agents "${AGENTS}" \
  --expected-user "${EXPECTED_USER}" \
  --bind-first-user "${BIND_FIRST_USER}" \
  --config-path "${DAEMON_CONFIG_FILE}"

# 4. Provision every policy directory emitted by macos_install (including nested ucode-plugins dirs).
provision_policy_dir() {
  local dir="$1"
  refuse_symlink "${dir}"
  install -d -o root -g wheel -m 0755 "${dir}"
  /bin/chmod -a "user:${WRITER_USER} allow list,search,readattr,add_file,delete_child" "${dir}" 2>/dev/null || true
  /bin/chmod +a "user:${WRITER_USER} allow list,search,readattr,add_file,delete_child" "${dir}"
}

while IFS= read -r policy_dir; do
  [ -z "${policy_dir}" ] && continue
  provision_policy_dir "${policy_dir}"
done < "${TMP_STAGE}/policy_dirs.txt"

# Provision root-only daemon.json directory with NO _ugwriter ACL.
refuse_symlink "${DAEMON_CONFIG_DIR}"
install -d -o root -g wheel -m 0755 "${DAEMON_CONFIG_DIR}"
/bin/chmod -N "${DAEMON_CONFIG_DIR}" 2>/dev/null || true
refuse_symlink "${DAEMON_CONFIG_FILE}"
install -o root -g wheel -m 0644 "${TMP_STAGE}/daemon.json" "${DAEMON_CONFIG_FILE}"
/bin/chmod -N "${DAEMON_CONFIG_FILE}" 2>/dev/null || true

refuse_symlink "${LOG_DIR}"
install -d -o "${WRITER_USER}" -g wheel -m 0750 "${LOG_DIR}"

# 5. Install secret-free pre-login baselines ONLY if no managed file exists yet.
#    Note: Claude Desktop plist is not modified here because Desktop plist refresh
#    is not yet wired into the prototype daemon's plan builder.
if [ ! -e "${CLAUDE_DIR}/managed-settings.json" ]; then
  refuse_symlink "${CLAUDE_DIR}/managed-settings.json"
  install -o root -g wheel -m 0644 \
    "${TMP_STAGE}/baselines/claude_code_managed_settings.json" \
    "${CLAUDE_DIR}/managed-settings.json"
fi

if [ ! -e "${CODEX_DIR}/requirements.toml" ]; then
  refuse_symlink "${CODEX_DIR}/requirements.toml"
  install -o root -g wheel -m 0644 \
    "${TMP_STAGE}/baselines/codex_requirements.toml" \
    "${CODEX_DIR}/requirements.toml"
fi

# 6. Validate and install LaunchDaemon and LaunchAgent plists.
/usr/bin/plutil -lint "${TMP_STAGE}/${WRITER_LABEL}.plist" >/dev/null
/usr/bin/plutil -lint "${TMP_STAGE}/${AGENT_LABEL}.plist" >/dev/null

refuse_symlink "${WRITER_PLIST}"
refuse_symlink "${AGENT_PLIST}"
install -o root -g wheel -m 0644 "${TMP_STAGE}/${WRITER_LABEL}.plist" "${WRITER_PLIST}"
install -o root -g wheel -m 0644 "${TMP_STAGE}/${AGENT_LABEL}.plist" "${AGENT_PLIST}"

# 7. Bootstrap (or reload) LaunchDaemon and active GUI user's LaunchAgent.
/bin/launchctl bootout "system/${WRITER_LABEL}" 2>/dev/null || true
/bin/launchctl bootstrap system "${WRITER_PLIST}"
/bin/launchctl kickstart -k "system/${WRITER_LABEL}"

CONSOLE_USER="$(/usr/bin/stat -f '%Su' /dev/console 2>/dev/null || true)"
if [ -n "${CONSOLE_USER}" ] && [ "${CONSOLE_USER}" != "root" ] && [ "${CONSOLE_USER}" != "loginwindow" ]; then
  CONSOLE_UID="$(/usr/bin/id -u "${CONSOLE_USER}" 2>/dev/null || true)"
  if [ -n "${CONSOLE_UID}" ]; then
    /bin/launchctl bootout "gui/${CONSOLE_UID}/${AGENT_LABEL}" 2>/dev/null || true
    /bin/launchctl bootstrap "gui/${CONSOLE_UID}" "${AGENT_PLIST}" || true
  fi
fi

echo "Unity Gateway daemon installed for ${WORKSPACE} (agents: ${AGENTS})."
