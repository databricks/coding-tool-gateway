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

Only a spawn tagged by this installation's unique marker is observed. The tag may be in
the actual assignment, `task_name`, or structured `items`. Unrelated tasks produce no
receipt and immediately return no override before any production command/authentication.
A tagged callback records whitelisted argument types/encodings before production starts.
If the actual `prompt`, `description`, or `message` contains a text candidate, the helper
invokes production `ug codex-router-hook route-subagent` with the original input bytes.
The marker never replaces or augments the assignment. Recognized Fernet-like strings,
redaction placeholders, JSON-encoded wrappers, and non-string/missing assignments are
observed and skipped without production/authentication. These are conservative observer
checks; a generic string is only a text candidate, not proof of readable task semantics.
The matching subprocess strips inherited routing
and session controls, then explicitly selects `SMART_ROUTER_CONFIG_VERSION=subagent_only_v1`.
Its hook stdin and production stdout pass through unchanged. Production failures retain
their exit status; a bounded timeout records failure and emits no override.

Read the limited evidence using the copied standalone script:

```bash
/absolute/path/to/python3 "$HOME/.codex/codex-desktop-routing-probe/probe.py" status \
  --codex-home "$HOME/.codex"
```

Status includes at most 64 receipts: session/call IDs, original/updated model, candidate
assignment hash/length, exit status, and native originator/provider when a readable transcript
metadata record matches the session. An absent originator remains unverified; a hook
receipt alone does not establish Desktop execution. Relevant decisions are selected by
session, call and assignment identity from the recent bounded production decision log;
rationale, prompts, headers and credentials are omitted. Status always says
`inference_verified: false`. Independently inspect native parent/child rollouts for actual
model selection, successful child file read, completion, and unchanged parent model.
No decision after a hook invocation can indicate a production routing fallback; no receipt
can indicate no matching plaintext assignment, unapproved hooks, or missing native support.
Amended observer receipts distinguish callback entry (`hook_invoked`), a tagged skip
(`skipped_no_plaintext_candidate`), an attempted production call (`forwarding_to_ug`),
and its return (`production_returned`). The initial receipt is saved before the process
starts and updated in place on return. Production return does not establish that a
gateway routing request occurred; a correlated decision remains separate evidence.
Encoded assignments have no candidate-assignment hash. Neither prompt text, ciphertext,
tokens nor arbitrary errors are included. Historical receipts may lack these fields.

## Explicit observer upgrade and rollback

The copied private hook is pinned independently from the source helper. To install this
amended observer, close Desktop and use the updated source helper explicitly:

```bash
/absolute/path/to/python3 /path/to/updated/codex_desktop_routing_probe.py upgrade \
  --codex-home "$HOME/.codex"
```

Upgrade replaces only this probe's private `probe.py`. It preserves exact manifest bytes,
the ORIGINAL `hooks.original` snapshot, installed hooks, marker, input file, profile,
model candidates and all native trust state. It verifies the installed hook fingerprint,
permissions and original snapshot, then requires the observer to match its recorded hash.
For the legacy manifest without that hash, the sole accepted legacy body is the script
from commit `7780907`, SHA-256
`96773b370beefefbdade5b3667930cb4f1cebef99a793b76c75406f79fc70e36`.
An arbitrary or edited script is refused. Upgrade keeps an exclusive pre-upgrade observer
snapshot and rechecks concurrent edits before replacing the observer atomically.
No trust approval is seeded or bypassed; restart Desktop and honor any native review.

This is one reversible observer upgrade per probe. Existing upgrade backups are never
overwritten. To roll back that observer change, close Desktop and run the updated source:

```bash
/absolute/path/to/python3 /path/to/updated/codex_desktop_routing_probe.py rollback-upgrade \
  --codex-home "$HOME/.codex"
```

Rollback requires the manifest, hooks, original snapshot, upgraded observer and saved
observer backup still to match their recorded identities. Concurrent edits cause refusal.
Backups remain private and retained. Ordinary `restore` continues to restore the ORIGINAL
hook configuration from before installation, including after an observer upgrade.

## Read-only diagnosis when receipts are empty

Use an updated source copy of this script for the command below. The installed private
`probe.py` is a separate pinned copy and may not have `diagnose`; do not overwrite it or
reinstall the probe to obtain this command. Diagnosis reads the existing manifest and
native rollouts without changing hooks, snapshots, features, providers or authentication.

```bash
/absolute/path/to/python3 /path/to/updated/codex_desktop_routing_probe.py diagnose \
  --codex-home "$HOME/.codex"
```

The command searches at most 64 rollout files and 512 directories under the selected
`CODEX_HOME/sessions`, newest directory/file names first, with a 16 MB total read budget
and bounded header/tail reads per file. It reports missing rollouts or a limited scan
explicitly; a limited scan cannot establish that no invocation happened. It selects
marker-containing parent sessions with readable metadata and children linked by native
parent ID. Parent matches can come from prose, so `marker_in_user_message` and actual
`tool_events` remain separate evidence.

For native `response_item` function calls, output contains only tool/call identity,
supplied model, marker-location booleans, paired response status and a finite known-error
classification. Prompts, code, output text, file contents and arbitrary errors are omitted.
An outer code-execution call mentioning `spawn_agent` is not reported as an actual spawn.
Assistant prose alone produces no tool invocation or error classification. Argument
structure now lists relevant field names/types and string encoding classes without values.
Top-level encryption metadata distinguishes absent, null, empty-array and nonempty-array
states; the older `encrypted_arguments_present=false` conflated the first three.
Redacted
arguments remain unknown: a visible-argument guard mismatch does not prove that the
actual hook input lacked plaintext. A task-name tag can select this amended observer even
when the marker is absent from the assignment. V1 structured `items` may tag observation
while still supplying no production-readable text candidate. Diagnose reports both scope
and candidate checks; it does not modify the installed observer.

Native model/provider/originator metadata is included when available. Child context
models and task-complete events may include inherited parent history and are labelled
accordingly. A task-complete event can also accompany a failure answer. Diagnosis always
leaves `inference_verified: false` and does not assert child success or hook invocation.

The upstream `rust-v0.166.0` source establishes these contracts:

- [Hook discovery](https://github.com/openai/codex/blob/rust-v0.166.0/codex-rs/hooks/src/engine/discovery.rs#L175)
  loads sibling `hooks.json` as well as TOML hooks from each permitted configuration layer.
  [Layer state](https://github.com/openai/codex/blob/rust-v0.166.0/codex-rs/config/src/state.rs#L225)
  uses the user config file's parent directory by default; hosts may supply a folder override.
- [Hook naming](https://github.com/openai/codex/blob/rust-v0.166.0/codex-rs/core/src/tools/registry.rs#L1077)
  maps default-namespace and V1-namespace spawn calls to canonical `spawn_agent`, with
  `Agent` as a matcher alias. [Input](https://github.com/openai/codex/blob/rust-v0.166.0/codex-rs/core/src/tools/registry.rs#L173)
  comes from JSON function arguments. V1 supports `message` or `items`; V2 requires
  `message` and `task_name` and its schema permits encrypted messages. Native code-mode
  dispatch uses the same [registry path](https://github.com/openai/codex/blob/rust-v0.166.0/codex-rs/core/src/tools/router.rs#L359).
- [Registry execution](https://github.com/openai/codex/blob/rust-v0.166.0/codex-rs/core/src/tools/registry.rs#L839)
  runs PreToolUse and applies its rewritten input before the handler. V1 and V2 handlers
  then prepare child configuration through the shared
  [model-selection validator](https://github.com/openai/codex/blob/rust-v0.166.0/codex-rs/core/src/agent/child_config.rs#L209).
  It compares the requested model exactly against the native offline model list and
  checks backend compatibility. That rejection is downstream of PreToolUse dispatch.

These source facts do not establish which path the user's alpha binary took. UG inventory
does not by itself establish the exact native spawn model list. After native approval is
confirmed, empty receipts still leave actual invocation, marker visibility and native
response unverified; inspect diagnosis before changing a model spelling or feature.

For the v2 message contract, production UG's `spawn_assignment` reads only nonempty
`prompt`, `description`, or `message` strings and explicitly excludes Fernet-like tokens;
it does not use task names or structured items as replacement route prompts. Upstream
[V2 schema](https://github.com/openai/codex/blob/rust-v0.166.0/codex-rs/core/src/tools/handlers/multi_agents_spec.rs#L647)
marks `message` as encryption-capable. The native
[logging path](https://github.com/openai/codex/blob/rust-v0.166.0/codex-rs/core/src/tools/router.rs#L56)
also replaces the whole argument log with `[plaintext arguments]` for the specific
`collaboration`/empty-encryption-vector source; otherwise function payload logging returns
its argument string. This means journal and runtime hook input need not be interchangeable.
That whole-argument redaction is not established by a JSON-object journal record. Compare
the new read-only structure report with an actual tagged callback receipt before deciding
whether this call supplied plaintext, encoding, or another representation. The observer
never decrypts, decodes, fabricates or substitutes an assignment for routing.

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
