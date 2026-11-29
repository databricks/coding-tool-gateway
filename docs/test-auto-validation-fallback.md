# Delayed Auto fallback probe

Test branch only. `UG_TEST_AUTO_VALIDATION_DELAY_SECONDS` replaces client-side
route validation with a delayed synthetic unsupported response. It does not
contact `routes:validate`. Model discovery and inference remain real.
Without this variable, validation and automatic switching retain their normal behavior.

Install the branch using the internal package proxy for Python dependencies:

```sh
uv tool install --reinstall --default-index https://pypi-proxy.cloud.databricks.com/simple \
  'git+https://github.com/databricks/unity-gateway.git@asteele/test-auto-validation-fallback'
```

Use an existing configured workspace and an Auto-enabled picker. Claude may need
`SMART_ROUTER_CONFIG_VERSION=subagent_auto_v0 ug configure --agents claude` to
configure its Auto rows. This command updates agent configuration; use a test machine.
Codex injects Auto at launch and requires stable Codex 0.171.0 or newer.

```sh
SMART_ROUTER_CONFIG_VERSION=subagent_auto_v0 \
UG_TEST_AUTO_VALIDATION_DELAY_SECONDS=60 \
ug claude --enable-smart-routing

SMART_ROUTER_CONFIG_VERSION=subagent_auto_v0 \
UG_TEST_AUTO_VALIDATION_DELAY_SECONDS=60 \
ug codex --enable-smart-routing
```

Run interactive Codex, not `ug codex app-server`. Do not pass `--model` or `resume`
when testing startup with Auto selected. Omnigent launches skip startup validation;
run these commands in a separate terminal without `ISAAC_LAUNCH_MODE=omni`.

1. Before launching, record the saved default in Claude's settings and Codex's config.
2. Confirm Auto is selected. Submit a harmless long-running prompt before the delay expires,
   such as `Run sleep 90, then reply PROBE_DONE. Do not edit files or spawn agents.`
3. Look for `AUTO_FALLBACK` dispatch and completion markers. Observe whether the
   normal underlying model replaces Auto immediately, after the turn, or after confirmation.
4. Open `/model` to verify the actual selection. Check that the turn completes normally.
5. Compare the saved default, exit, and relaunch without the test variable to check persistence.

The delay begins when startup validation starts, not when the first prompt is sent.
Allowed delays are 0 through 300 seconds. The fixture deliberately bypasses the normal
10-second validation deadline; Claude's test watcher also waits for the configured delay.
Increase the delay if first-run setup takes too long.

Claude deliberately uses the existing native model command, which may queue the change
or save a default. Codex sends `thread/settings/update` and does not send a config write
for the fallback. This branch measures those behaviors; it does not guarantee them.
Use disposable agent settings if the saved default must be preserved.

Observed locally on 2026-11-29: Codex 0.171.0 completed fallback in 0.005 seconds
during an active turn, selected the normal model in `/model`, and retained the saved
model across restart. Claude 2.1.325 queued the same-target command until after its
turn, completed without confirmation after 8.114 seconds, and saved the underlying
model as the new default in isolated settings.

Unset `UG_TEST_AUTO_VALIDATION_DELAY_SECONDS` to stop injecting failures. Reinstall the
normal UG release after testing. This branch does not implement validation-result reuse,
picker rejection, or retry policy.
