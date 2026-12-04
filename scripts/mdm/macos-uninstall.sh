#!/bin/bash
# Uninstall Unity Gateway and clean up its settings (works standalone or via MDM).
set -euo pipefail
export PATH=/usr/bin:/bin:/usr/sbin:/sbin:/usr/local/bin

usage() {
  printf '%s\n' 'Usage: sudo macos-uninstall.sh [--dry-run] [--purge-agent-settings] [--skip-revert] [--remove-mdm-tools] [--user NAME ... | --all-users]' \
    'Default: revert selected users and machine settings, then remove ug-owned files.' \
    '--purge-agent-settings also deletes unrelated agent settings for selected users.' \
    '--skip-revert skips restoration; --remove-mdm-tools also removes MDM companion tools.'
}

# Jamf passes mount point, computer name and current user before script parameters.
if [ "$#" -ge 3 ] && [[ "$1" != -* ]]; then shift 3; fi
dry_run=0 purge=0 skip=0 remove_tools=0 all_users=0
users=() user_count=0
while [ "$#" -gt 0 ]; do
  case "$1" in
    '') ;;
    --help|-h) usage; exit 0 ;;
    --dry-run) dry_run=1 ;;
    --purge-agent-settings) purge=1 ;;
    --skip-revert) skip=1 ;;
    --remove-mdm-tools) remove_tools=1 ;;
    --all-users) all_users=1 ;;
    --user) [ "$#" -ge 2 ] && [ -n "$2" ] || { usage >&2; exit 2; }; users+=("$2"); user_count=$((user_count + 1)); shift ;;
    *) printf 'Unknown option: %s\n' "$1" >&2; usage >&2; exit 2 ;;
  esac
  shift
done
[ "$(id -u)" -eq 0 ] || { printf 'Run this script as root with sudo.\n' >&2; exit 1; }
[ "$all_users" -eq 0 ] || [ "$user_count" -eq 0 ] || { printf 'Use --user or --all-users, not both.\n' >&2; exit 2; }

warnings=0
warn() { printf 'WARNING: %s\n' "$*" >&2; warnings=$((warnings + 1)); }
run() {
  printf '%s' "$( [ "$dry_run" -eq 1 ] && printf '[dry run] ' )"
  printf '%q ' "$@"; printf '\n'
  [ "$dry_run" -eq 1 ] || "$@"
}
remove() {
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
    run rm -rf -- "$path"
  done
}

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
homes=() uids=() valid_users=() valid_count=0
for user in "${users[@]+"${users[@]}"}"; do
  case "$user" in ''|root|*[!a-zA-Z0-9_.-]*) warn "Skipping invalid user: $user"; continue ;; esac
  uid=$(id -u "$user" 2>/dev/null || true)
  home=$(dscl . -read "/Users/$user" NFSHomeDirectory 2>/dev/null | cut -d ' ' -f 2- || true)
  if [ -z "$uid" ] || [ "$uid" -lt 500 ] || [ -z "$home" ] || [ "$home" = / ] || [ ! -d "$home" ] || [ -L "$home" ]; then
    warn "Cannot resolve a real home for $user; skipped."
    continue
  fi
  if [ "$all_users" -eq 1 ] && [ "$home" != "/Users/$user" ]; then
    warn "Skipping $user: account home does not match /Users/$user."
    continue
  fi
  valid_users+=("$user"); homes+=("$home"); uids+=("$uid"); valid_count=$((valid_count + 1))
done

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
root_ug=
for candidate in /usr/local/bin/ug /var/root/.local/bin/ug; do
  if trusted_binary "$candidate"; then root_ug=$candidate; break; fi
done

fallback=0
if [ "$skip" -eq 1 ]; then
  warn 'Revert skipped; shared agent settings may still reference ug.'
elif [ "$dry_run" -eq 1 ]; then
  for ((i=0; i<valid_count; i++)); do
    user_command "${valid_users[$i]}" "${homes[$i]}" /bin/sh -c 'command -v ug >/dev/null && ug revert </dev/null'
  done
  if [ -n "$root_ug" ]; then
    run /usr/bin/env -i HOME=/var/root PATH=/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin "$root_ug" revert
  else
    printf '[dry run] No trusted machine ug found; shared managed settings will be deleted as fallback.\n'
    fallback=1
  fi
  printf '[dry run] If any revert fails or ug is missing, shared managed settings will be deleted as fallback.\n'
else
  for ((i=0; i<valid_count; i++)); do
    if ! user_command "${valid_users[$i]}" "${homes[$i]}" /bin/sh -c 'command -v ug >/dev/null && ug revert </dev/null'; then
      warn "ug revert failed or ug is missing for ${valid_users[$i]}; using manual fallback."
      fallback=1
    fi
  done
  if [ -z "$root_ug" ] || ! run /usr/bin/env -i HOME=/var/root PATH=/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin "$root_ug" revert </dev/null; then
    warn 'Machine ug revert failed or no trusted ug was found; using manual fallback.'
    fallback=1
  fi
fi
if [ "$fallback" -eq 1 ]; then
  warn 'Fallback deletes shared managed agent files and cannot remove ug entries from shared per-user settings; inspect those settings manually.'
fi

for ((i=0; i<valid_count; i++)); do
  user=${valid_users[$i]} home=${homes[$i]} uid=${uids[$i]}
  if launchctl print "gui/$uid/com.databricks.ug-codex-otel" >/dev/null 2>&1; then
    run launchctl bootout "gui/$uid/com.databricks.ug-codex-otel" || warn "Could not unload Codex service for $user."
  fi
  # Run file cleanup as the user so links in a home cannot redirect root's deletions.
  user_command "$user" "$home" /bin/sh -c '
    set -e
    for path in "$HOME/.ucode" "$HOME/.claude/ucode-settings.json" "$HOME/.claude.json.ug.lock" \
      "$HOME/.codex/ucode.config.toml" "$HOME/.copilot/ucode.env" "$HOME/.copilot/ucode-mcp-config.json" \
      "$HOME/.copilot/ug-providers-"*.json "$HOME/.gemini/ucode.env" \
      "$HOME/Library/LaunchAgents/com.databricks.ug-codex-otel.plist"; do
      [ ! -e "$path" ] && [ ! -L "$path" ] || rm -rf -- "$path"
    done
    if [ "$1" = 1 ]; then
      for path in "$HOME/.claude/settings.json" "$HOME/.claude/settings.local.json" "$HOME/.claude/skills" \
        "$HOME/.claude.json" "$HOME/Library/Application Support/Claude-3p" "$HOME/.codex/config.toml" \
        "$HOME/.copilot/mcp-config.json" "$HOME/.gemini/config/skills.json" "$HOME/.gemini/config/mcp_config.json" \
        "$HOME/.cursor/mcp.json" "$HOME/.agents/skills" \
        "$HOME/.vscode/extensions/databricks.unity-gateway-"* "$HOME/.vscode-insiders/extensions/databricks.unity-gateway-"*; do
        [ ! -e "$path" ] && [ ! -L "$path" ] || rm -rf -- "$path"
      done
      if command -v code >/dev/null 2>&1; then code --uninstall-extension databricks.unity-gateway || :; fi
    fi
  ' sh "$purge" || warn "Could not remove all user files for $user."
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

remove /var/root/.ucode /etc/unitygateway/managed-settings.json /etc/unitygateway/agents-state.json \
  '/Library/Application Support/UnityGateway' '/Library/Application Support/ClaudeCode/ucode-plugins' \
  '/Library/Application Support/Claude/org-plugins/ug'
if [ "$fallback" -eq 1 ] || [ "$purge" -eq 1 ] || [ "$skip" -eq 1 ]; then
  remove '/Library/Application Support/ClaudeCode/managed-settings.json' \
    '/Library/Managed Preferences/com.anthropic.claudefordesktop.plist' \
    /etc/codex/managed_config.toml /etc/codex/ug-model-catalog.json /etc/codex/requirements.toml /etc/codex/config.toml
fi
if [ -d /etc/unitygateway ] && [ ! -L /etc/unitygateway ]; then run rmdir /etc/unitygateway 2>/dev/null || true; fi

for rc in /etc/zshrc /etc/bashrc; do
  [ -f "$rc" ] && [ ! -L "$rc" ] || continue
  if ! awk '/^# BEGIN unity-gateway/ { if (inside) exit 1; inside=1; next } /^# END unity-gateway/ { if (!inside) exit 1; inside=0 } { next } END { if (inside) exit 1 }' "$rc"; then
    warn "Malformed unity-gateway markers in $rc; left unchanged."
    continue
  fi
  if grep -q '^# BEGIN unity-gateway' "$rc"; then
    if [ "$dry_run" -eq 1 ]; then printf '[dry run] Strip unity-gateway block from %s\n' "$rc"; else
      sed -i '' '/^# BEGIN unity-gateway/,/^# END unity-gateway/d' "$rc"
    fi
  fi
done

prefix=/usr/local/unity-gateway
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
