set -euo pipefail
test "$GITHUB_ACTIONS" = true
test "$(uname -s)" = Darwin
case "$1" in
  inference-file|skill|skill-routing-on|routing-on|routing-off|mcp) capability="$1" ;;
  *) exit 2 ;;
esac
mkdir -p "$RUNNER_TEMP/macos-cowork-evidence"
(
  /usr/bin/pmset -g custom > "$RUNNER_TEMP/macos-cowork-evidence/$capability-power-custom.txt" 2>&1 || true
  /usr/bin/pmset -g assertions > "$RUNNER_TEMP/macos-cowork-evidence/$capability-power-assertions.txt" 2>&1 || true
  "$UG_COWORK_PYTHON" -c 'import json,time; c=time.get_clock_info("monotonic"); print(json.dumps({"implementation":c.implementation,"adjustable":c.adjustable,"resolution":c.resolution}))' > "$RUNNER_TEMP/macos-cowork-evidence/$capability-clock-info.json"
  while true; do
    date -u '+%Y-%m-%dT%H:%M:%SZ'
    "$UG_COWORK_PYTHON" -c 'import json,time; print(json.dumps({"wall":time.time(),"monotonic":time.monotonic()}))'
    sysctl vm.loadavg
    vm_stat
    if ! top -l 2 -s 1 -n 0; then
      echo 'CPU usage snapshot unavailable'
    fi
    ps -axo pid=,ppid=,%cpu=,rss=,comm= | sort -k3,3nr | awk 'NR <= 12'
    sleep 10
  done
) > "$RUNNER_TEMP/macos-cowork-evidence/$capability-resources.log" &
sampler_pid=$!
trap 'kill "$sampler_pid" 2>/dev/null || true; wait "$sampler_pid" 2>/dev/null || true' EXIT
"$UG_COWORK_PYTHON" scripts/cowork-inference/macos/terminal.py --capability "$capability"
