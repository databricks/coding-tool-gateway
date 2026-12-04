#!/bin/bash
# Uninstall Unity Gateway and clean up its settings (works standalone or via MDM).
set -euo pipefail
export PATH=/usr/bin:/bin:/usr/sbin:/sbin:/usr/local/bin

dry_run=0
purge=0
skip=0
remove_tools=0
all_users=0
users=()
user_count=0
warnings=0

usage() {
  printf '%s\n' \
    'Usage: sudo macos-uninstall.sh [--dry-run] [--purge-agent-settings] [--skip-revert] [--remove-mdm-tools] [--user NAME ... | --all-users]' \
    'Default: revert selected users and machine settings, remove ug-owned files, and uninstall ug.' \
    '--purge-agent-settings deletes all listed agent settings on the device, including user-authored Claude/Codex/Copilot/Gemini/Cursor configs, skills, Claude-3p profiles, .ucode backups, and machine-managed Claude/Codex configs.' \
    '--skip-revert skips ug revert (preserving recovery state and shared managed files unless --purge-agent-settings is also set).' \
    '--remove-mdm-tools also removes MDM companion tools linked into /usr/local/unity-gateway.'
}

warn() { printf 'WARNING: %s\n' "$*" >&2; warnings=$((warnings + 1)); }

run() {
  printf '%s' "$( [ "$dry_run" -eq 1 ] && printf '[dry run] ' )"
  printf '%q ' "$@"; printf '\n'
  [ "$dry_run" -eq 1 ] || "$@"
}

remove() {
  local path parent
  for path in "$@"; do
    [ -e "$path" ] || [ -L "$path" ] || continue
    case "$path" in
      /etc/*) [ -d /private/etc ] && path="/private$path" ;;
      /var/*) [ -d /private/var ] && path="/private$path" ;;
    esac
    parent=${path%/*}
    while [ -n "$parent" ] && [ "$parent" != / ]; do
      if [ -L "$parent" ]; then warn "Leaving $path: linked parent $parent."; continue 2; fi
      parent=${parent%/*}
    done
    run rm -rf -- "$path" || warn "Could not remove $path."
  done
}

parse_args() {
  dry_run=0; purge=0; skip=0; remove_tools=0; all_users=0
  users=(); user_count=0
  # Jamf passes mount point, computer name and current user before script parameters.
  if [ "$#" -ge 3 ] && [[ "$1" != -* ]]; then shift 3; fi
  while [ "$#" -gt 0 ]; do
    case "$1" in
      '') ;;
      --help|-h) usage; exit 0 ;;
      --dry-run) dry_run=1 ;;
      --purge-agent-settings) purge=1 ;;
      --skip-revert) skip=1 ;;
      --remove-mdm-tools) remove_tools=1 ;;
      --all-users) all_users=1 ;;
      --user)
        [ "$#" -ge 2 ] && [ -n "$2" ] && [[ "$2" != -* ]] || { usage >&2; exit 2; }
        users+=("$2"); user_count=$((user_count + 1)); shift
        ;;
      *) printf 'Unknown option: %s\n' "$1" >&2; usage >&2; exit 2 ;;
    esac
    shift
  done
  if [ "$all_users" -eq 1 ] && [ "$user_count" -gt 0 ]; then
    printf 'Use --user or --all-users, not both.\n' >&2
    exit 2
  fi
}

resolve_user_home() {
  local user=$1 home=
  if command -v dscacheutil >/dev/null 2>&1; then
    home=$(dscacheutil -q user -a name "$user" 2>/dev/null | awk '/^dir: /{sub(/^dir: /, ""); print; exit}' || true)
  fi
  if [ -z "$home" ] && command -v dscl >/dev/null 2>&1 && command -v plutil >/dev/null 2>&1; then
    home=$(dscl -plist . -read "/Users/$user" NFSHomeDirectory 2>/dev/null \
      | plutil -extract 'dsAttrTypeStandard:NFSHomeDirectory.0' raw - 2>/dev/null || true)
  fi
  printf '%s' "$home"
}

user_command() {
  local user=$1 home=$2; shift 2
  run /usr/bin/sudo -H -u "$user" /usr/bin/env -i "HOME=$home" "USER=$user" "LOGNAME=$user" \
    "PATH=$home/.local/bin:/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin" "$@"
}

# Do not execute a user-writable ug or uv executable as root.
trusted_binary() {
  local path=$1 dir info owner mode target count=0
  while :; do
    dir=$(cd -P "${path%/*}" 2>/dev/null && pwd) || return 1
    path=$dir/${path##*/}
    while :; do
      info=$(stat -f '%u %Lp' "$dir" 2>/dev/null) || return 1
      owner=${info%% *}; mode=${info#* }
      [ "$owner" = 0 ] && [ $((8#$mode & 8#22)) -eq 0 ] || return 1
      [ "$dir" = / ] && break
      dir=${dir%/*}; [ -n "$dir" ] || dir=/
    done
    if [ -L "$path" ]; then
      count=$((count + 1)); [ "$count" -le 16 ] || return 1
      target=$(readlink "$path") || return 1
      case "$target" in /*) path=$target ;; *) path=${path%/*}/$target ;; esac
    else
      [ -f "$path" ] && [ -x "$path" ] || return 1
      info=$(stat -f '%u %Lp' "$path" 2>/dev/null) || return 1
      owner=${info%% *}; mode=${info#* }
      [ "$owner" = 0 ] && [ $((8#$mode & 8#22)) -eq 0 ] || return 1
      return 0
    fi
  done
}

strip_rc_block() {
  local rc=$1
  [ -f "$rc" ] && [ ! -L "$rc" ] || return 0
  if ! awk '/^# BEGIN unity-gateway/ { if (inside) exit 1; inside=1; next } /^# END unity-gateway/ { if (!inside) exit 1; inside=0 } { next } END { if (inside) exit 1 }' "$rc"; then
    warn "Malformed unity-gateway markers in $rc; left unchanged."
    return 0
  fi
  if grep -q '^# BEGIN unity-gateway' "$rc"; then
    if [ "$dry_run" -eq 1 ]; then
      printf '[dry run] Strip unity-gateway block from %s\n' "$rc"
    elif [ "$(uname -s)" = Darwin ]; then
      sed -i '' '/^# BEGIN unity-gateway/,/^# END unity-gateway/d' "$rc" || warn "Could not update $rc."
    else
      sed -i '/^# BEGIN unity-gateway/,/^# END unity-gateway/d' "$rc" || warn "Could not update $rc."
    fi
  fi
}

remove_owned_desktop_plist() {
  local plist=${1:-/Library/Managed Preferences/com.anthropic.claudefordesktop.plist}
  local expected_helper=${2:-/Library/Application Support/UnityGateway/claude-desktop-mdm/ug}
  local helper=
  [ -e "$plist" ] || [ -L "$plist" ] || return 0
  if ! command -v plutil >/dev/null 2>&1; then
    warn "Cannot inspect $plist without plutil; leaving it untouched."
    return 1
  fi
  helper=$(plutil -extract inferenceCredentialHelper raw -o - "$plist" 2>/dev/null || true)
  if [ "$helper" = "$expected_helper" ]; then
    remove "$plist"
    return 0
  fi
  warn "Leaving $plist: inferenceCredentialHelper does not belong to Unity Gateway."
  return 0
}

main() {
  parse_args "$@"
  [ "$(id -u)" -eq 0 ] || { printf 'Run this script as root with sudo.\n' >&2; exit 1; }

  local user home uid i
  if [ "$all_users" -eq 1 ]; then
    for home in /Users/*; do
      [ -d "$home" ] && [ ! -L "$home" ] || continue
      user=${home##*/}
      [ "$user" != Shared ] || continue
      if id -u "$user" >/dev/null 2>&1; then users+=("$user"); user_count=$((user_count + 1)); fi
    done
  elif [ "$user_count" -eq 0 ]; then
    user=${SUDO_USER:-}
    if [ -z "$user" ] || [ "$user" = root ]; then user=$(stat -f %Su /dev/console 2>/dev/null || true); fi
    if [ -n "$user" ] && [ "$user" != root ] && [ "$user" != loginwindow ]; then users+=("$user"); user_count=$((user_count + 1)); fi
  fi
  if [ "$user_count" -eq 0 ]; then warn 'No target users found; use --user or --all-users to clean user profiles.'; fi

  # Resolve homes using the account directory rather than the caller's HOME.
  local homes=() uids=() valid_users=() user_revert_ok=() valid_count=0
  for user in "${users[@]+"${users[@]}"}"; do
    case "$user" in ''|root|*[!a-zA-Z0-9_.-]*) warn "Skipping invalid user: $user"; continue ;; esac
    uid=$(id -u "$user" 2>/dev/null || true)
    home=$(resolve_user_home "$user")
    if [ -z "$uid" ] || [ "$uid" -lt 500 ] || [ -z "$home" ] || [ "$home" = / ] || [ ! -d "$home" ] || [ -L "$home" ]; then
      warn "Cannot resolve a real home for $user; skipped."
      continue
    fi
    if [ "$all_users" -eq 1 ] && [ "$home" != "/Users/$user" ]; then
      warn "Skipping $user: account home does not match /Users/$user."
      continue
    fi
    valid_users+=("$user"); homes+=("$home"); uids+=("$uid"); user_revert_ok+=(0); valid_count=$((valid_count + 1))
  done

  local root_ug= candidate
  for candidate in /usr/local/bin/ug /var/root/.local/bin/ug; do
    if trusted_binary "$candidate"; then root_ug=$candidate; break; fi
  done

  local machine_revert_ok=0 machine_fallback=0
  if [ "$skip" -eq 1 ]; then
    warn 'Revert skipped; shared agent settings may still reference ug.'
  elif [ "$dry_run" -eq 1 ]; then
    for ((i=0; i<valid_count; i++)); do
      user_command "${valid_users[$i]}" "${homes[$i]}" /bin/sh -c 'command -v ug >/dev/null && ug revert </dev/null'
      user_revert_ok[$i]=1
    done
    if [ -n "$root_ug" ]; then
      run /usr/bin/env -i HOME=/var/root PATH=/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin "$root_ug" revert
      machine_revert_ok=1
    else
      printf '[dry run] No trusted machine ug found; fallback preserves unrelated shared managed settings and retains recovery state.\n'
      machine_fallback=1
    fi
  else
    for ((i=0; i<valid_count; i++)); do
      if user_command "${valid_users[$i]}" "${homes[$i]}" /bin/sh -c 'command -v ug >/dev/null && ug revert </dev/null'; then
        user_revert_ok[$i]=1
      else
        warn "ug revert failed or ug is missing for ${valid_users[$i]}; keeping ~/.ucode recovery state unless --purge-agent-settings is set."
      fi
    done
    if [ -n "$root_ug" ] && run /usr/bin/env -i HOME=/var/root PATH=/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin "$root_ug" revert </dev/null; then
      machine_revert_ok=1
    else
      warn 'Machine ug revert failed or no trusted ug was found; using ownership-aware fallback.'
      machine_fallback=1
    fi
  fi

  local remove_user_ucode
  for ((i=0; i<valid_count; i++)); do
    user=${valid_users[$i]} home=${homes[$i]} uid=${uids[$i]}
    if launchctl print "gui/$uid/com.databricks.ug-codex-otel" >/dev/null 2>&1; then
      run launchctl bootout "gui/$uid/com.databricks.ug-codex-otel" || warn "Could not unload Codex service for $user."
    fi
    remove_user_ucode=0
    if [ "${user_revert_ok[$i]}" -eq 1 ] || [ "$purge" -eq 1 ]; then
      remove_user_ucode=1
    else
      warn "Keeping $home/.ucode for $user because ug revert did not succeed."
    fi
    # Run file cleanup as the user so links in a home cannot redirect root's deletions.
    user_command "$user" "$home" /bin/sh -c '
      set -e
      remove_ucode=$1
      purge_all=$2
      if [ "$remove_ucode" = 1 ]; then
        [ ! -e "$HOME/.ucode" ] && [ ! -L "$HOME/.ucode" ] || rm -rf -- "$HOME/.ucode"
      fi
      for path in "$HOME/.claude/ucode-settings.json" "$HOME/.claude.json.ug.lock" \
        "$HOME/.codex/ucode.config.toml" "$HOME/.copilot/ucode.env" "$HOME/.copilot/ucode-mcp-config.json" \
        "$HOME/.copilot/ug-providers-"*.json "$HOME/.gemini/ucode.env" \
        "$HOME/Library/LaunchAgents/com.databricks.ug-codex-otel.plist"; do
        [ ! -e "$path" ] && [ ! -L "$path" ] || rm -rf -- "$path"
      done
      if [ "$purge_all" = 1 ]; then
        if command -v code >/dev/null 2>&1; then code --uninstall-extension databricks.unity-gateway || :; fi
        for path in "$HOME/.claude/settings.json" "$HOME/.claude/settings.local.json" "$HOME/.claude/skills" \
          "$HOME/.claude.json" "$HOME/Library/Application Support/Claude-3p" "$HOME/.codex/config.toml" \
          "$HOME/.copilot/mcp-config.json" "$HOME/.gemini/config/skills.json" "$HOME/.gemini/config/mcp_config.json" \
          "$HOME/.cursor/mcp.json" "$HOME/.agents/skills" \
          "$HOME/.vscode/extensions/databricks.unity-gateway-"* "$HOME/.vscode-insiders/extensions/databricks.unity-gateway-"*; do
          [ ! -e "$path" ] && [ ! -L "$path" ] || rm -rf -- "$path"
        done
      fi
    ' sh "$remove_user_ucode" "$purge" || warn "Could not remove all user files for $user."
    user_command "$user" "$home" /bin/sh -c '
      if command -v uv >/dev/null 2>&1; then
        unset UV_TOOL_DIR UV_TOOL_BIN_DIR UV_PYTHON_INSTALL_DIR
        installed=$(uv tool list 2>/dev/null || true)
        for package in unity-gateway ucode; do
          printf "%s\n" "$installed" | grep -qE "^${package} " && uv tool uninstall "$package" || :
        done
      else
        exit 1
      fi
    ' || warn "Could not run user uv cleanup for $user; check their uv tool installs."
  done

  # Remove owned Desktop MDM policy before deleting its helper directory.
  if remove_owned_desktop_plist; then
    remove '/Library/Application Support/UnityGateway' '/Library/Application Support/Claude/org-plugins/ug'
  else
    warn 'Keeping /Library/Application Support/UnityGateway and Claude Desktop org plugin because Desktop policy could not be checked.'
  fi
  remove /etc/unitygateway/managed-settings.json /etc/codex/ug-model-catalog.json \
    '/Library/Application Support/ClaudeCode/ucode-plugins'
  if [ "$machine_revert_ok" -eq 1 ] || [ "$purge" -eq 1 ]; then
    remove /var/root/.ucode /etc/unitygateway/agents-state.json
  else
    [ ! -e /var/root/.ucode ] || warn 'Keeping /var/root/.ucode because machine ug revert did not succeed.'
    [ ! -e /etc/unitygateway/agents-state.json ] || warn 'Keeping /etc/unitygateway/agents-state.json because machine ug revert did not succeed.'
  fi
  if [ "$purge" -eq 1 ]; then
    remove '/Library/Application Support/ClaudeCode/managed-settings.json' \
      /etc/codex/managed_config.toml /etc/codex/requirements.toml /etc/codex/config.toml
  elif [ "$machine_fallback" -eq 1 ] || [ "$skip" -eq 1 ]; then
    local shared
    for shared in '/Library/Application Support/ClaudeCode/managed-settings.json' \
      /etc/codex/managed_config.toml /etc/codex/requirements.toml /etc/codex/config.toml; do
      if [ -e "$shared" ] || [ -L "$shared" ]; then
        warn "Leaving shared policy file $shared (revert did not run or failed; remove manually or re-run with --purge-agent-settings)."
      fi
    done
  fi
  if [ -d /etc/unitygateway ] && [ ! -L /etc/unitygateway ]; then run rmdir /etc/unitygateway 2>/dev/null || true; fi

  local rc
  for rc in /etc/zshrc /etc/bashrc; do strip_rc_block "$rc"; done

  local prefix=/usr/local/unity-gateway installed package bin link target
  if trusted_binary /usr/local/bin/uv; then
    installed=$(/usr/bin/env UV_TOOL_DIR="$prefix/tools" UV_TOOL_BIN_DIR=/usr/local/bin UV_PYTHON_INSTALL_DIR="$prefix/python" /usr/local/bin/uv tool list 2>/dev/null || true)
    for package in unity-gateway ucode; do
      if printf '%s\n' "$installed" | grep -qE "^${package} "; then
        run /usr/bin/env UV_TOOL_DIR="$prefix/tools" UV_TOOL_BIN_DIR=/usr/local/bin UV_PYTHON_INSTALL_DIR="$prefix/python" /usr/local/bin/uv tool uninstall "$package" || true
      fi
    done
  elif [ -e "$prefix/tools" ]; then
    warn 'No trusted MDM uv found; removing the MDM tool directory directly.'
  fi
  remove /usr/local/bin/ug /usr/local/bin/ucode "$prefix/tools" "$prefix/python" "$prefix"/.tmp-*
  if [ "$remove_tools" -eq 1 ]; then
    for bin in codex codex-code-mode-host claude databricks uv; do
      link=/usr/local/bin/$bin
      if [ -L "$link" ]; then
        target=$(readlink "$link")
        case "$target" in "$prefix"/*) remove "$link" ;; *) warn "Leaving $link (not linked into $prefix)." ;; esac
      elif [ -e "$link" ]; then warn "Leaving $link (MDM ownership cannot be established)."; fi
    done
    remove "$prefix"
  elif [ -d "$prefix" ] && [ ! -L "$prefix" ]; then
    run rmdir "$prefix" 2>/dev/null || printf 'Keeping companion files in %s\n' "$prefix"
  fi
  if command -v pkgutil >/dev/null 2>&1 && pkgutil --pkg-info com.databricks.unitygateway.dev >/dev/null 2>&1; then
    run pkgutil --forget com.databricks.unitygateway.dev || warn 'Could not forget legacy package receipt.'
  fi
  printf '\nUnity Gateway uninstall %s. Warnings: %s.\n' "$( [ "$dry_run" -eq 1 ] && printf 'previewed' || printf 'finished' )" "$warnings"
}

if [[ "${BASH_SOURCE[0]}" == "$0" ]]; then
  main "$@"
fi
