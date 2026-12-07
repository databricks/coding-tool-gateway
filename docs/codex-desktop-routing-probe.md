# Manual Codex Desktop routing probe

Use this helper with an already working Desktop gateway setup. It adds one user-owned
entry to `$CODEX_HOME/hooks.json` (default `~/.codex/hooks.json`) and creates a private
`codex-desktop-routing-probe` directory beside it. Existing hooks remain present.
Provider, authentication, catalog, feature flags, and machine settings stay unchanged.
This is a manual validation adapter; `ug configure` does not install Desktop routing.

Use an existing Python 3.9+ interpreter and the absolute path to your installed `ug`
executable. No library installation is needed. The installer checks the pinned executable's
bare `--version`, which UG handles without loading its CLI/authentication path. Keep that
Python installation available: the hook pins its absolute interpreter and a copied script,
so the source checkout need not remain available.

Close Desktop before installation. Supply your own workspace, saved profile, and allowed
child models explicitly. Use models already present in your working gateway configuration.
For an observable rewrite, choose an original requested child model outside the two router
candidates. The helper passes the saved profile to production UG; it never uses `--use-pat`
or reads/writes bearer tokens. Do not run it with `sudo`.

```bash
/absolute/path/to/python3 scripts/codex_desktop_routing_probe.py install \
  --ug-binary /absolute/path/to/ug \
  --workspace https://YOUR-WORKSPACE \
  --profile YOUR-EXPLICIT-SAVED-PROFILE \
  --model FIRST-ALLOWED-CHILD-MODEL \
  --model SECOND-ALLOWED-CHILD-MODEL \
  --requested-model ORIGINAL-CHILD-MODEL
```

For a custom native home, append `--codex-home /absolute/path/to/codex-home` to every
command. An origin workspace URL with a selector uses explicit `--workspace-id ID`.
An existing probe directory is never overwritten, including after restore. A separate
`--probe-dir /absolute/path/to/new-directory` can retain a later independent probe; use
the same directory on its status and restore commands.

The installer prints one prompt referring to a newly generated local file. Its fresh
contents are omitted from the prompt and status. Restart Desktop, approve the native
hook through **Review hooks** / **Settings > Hooks**, and send that printed prompt in a
new conversation. Approval is manual. The helper does not change v1/v2 or code-mode
features; missing native functionality is evidence to investigate, not a reason for
an automatic runtime upgrade.

Only a spawn assignment containing this installation's unique marker invokes production
`ug codex-router-hook route-subagent`. Other calls immediately return no override before
any production command/authentication. The matching subprocess strips inherited routing
and session controls, then explicitly selects `SMART_ROUTER_CONFIG_VERSION=subagent_only_v1`.
Its hook stdin and production stdout pass through unchanged. Production failures retain
their exit status; a bounded timeout records failure and emits no override.

Read the limited evidence using the copied standalone script:

```bash
/absolute/path/to/python3 "$HOME/.codex/codex-desktop-routing-probe/probe.py" status \
  --codex-home "$HOME/.codex"
```

Status includes at most 64 receipts: session/call IDs, original/updated model, assignment
hash/length, exit status, and native originator/provider when a readable transcript
metadata record matches the session. An absent originator remains unverified; a hook
receipt alone does not establish Desktop execution. Relevant decisions are selected by
session, call and assignment identity from the recent bounded production decision log;
rationale, prompts, headers and credentials are omitted. Status always says
`inference_verified: false`. Independently inspect native parent/child rollouts for actual
model selection, successful child file read, completion, and unchanged parent model.
No decision after a hook invocation can indicate a production routing fallback; no receipt
can indicate no matching plaintext assignment, unapproved hooks, or missing native support.

Close Desktop and restore using:

```bash
/absolute/path/to/python3 "$HOME/.codex/codex-desktop-routing-probe/probe.py" restore \
  --codex-home "$HOME/.codex"
```

Restore requires the current hook bytes and permissions to match this installation.
Later edits cause refusal; the script preserves both the edited file and original
snapshot for manual reconciliation. Otherwise it restores exact original bytes/mode,
or removes the hooks file if none existed. Native trust changes that alter this file
also trigger conservative refusal. Restart Desktop after restoration.

The private directory and snapshot remain. They may include pre-existing hook commands;
share only status output, not the whole directory or native configuration. No native
pass is claimed by installation, offline tests, hook output, or a router decision alone.
