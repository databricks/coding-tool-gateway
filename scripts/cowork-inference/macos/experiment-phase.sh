set -euo pipefail
test "$GITHUB_ACTIONS" = true
test "$(uname -s)" = Darwin
case "$1" in
  inference-file|skill|routing-on|routing-off) capability="$1" ;;
  *) exit 2 ;;
esac
mkdir -p "$RUNNER_TEMP/macos-cowork-evidence"
(
  while true; do
    date -u '+%Y-%m-%dT%H:%M:%SZ'
    sysctl vm.loadavg
    vm_stat
    sleep 10
  done
) > "$RUNNER_TEMP/macos-cowork-evidence/$capability-resources.log" &
sampler_pid=$!
trap 'kill "$sampler_pid" 2>/dev/null || true; wait "$sampler_pid" 2>/dev/null || true' EXIT
"$UG_COWORK_PYTHON" scripts/cowork-inference/macos/terminal.py --capability "$capability"
