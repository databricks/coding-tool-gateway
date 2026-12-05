"""Focused tests for the PTY paste/submit and fail-open fixes in claude_pty.py.

These tests cover:
- Paste and Enter are separate writes with PASTE_SUBMIT_DELAY_S gap (Bug A fix).
- Enter is retried when no submission signal arrives (Bug B fix).
- Enter stops retrying once the submission signal fires (Bug B fix).
- Switch-timeout path submits the prompt (Bug C fix).
- Persist-timeout path does not SIGTERM and submits (Bug C fix).
- waiting_to_switch timeout submits without /model (Bug D fix).
- Every write into the input box first clears the blocked prompt that Claude Code
  keeps there, so /model runs as a command and the replay is not mangled (Bug E fix).
- A prompt that was one paste is replayed without Claude Code's paste markers, so it
  is not wrapped twice.
"""

from __future__ import annotations

import sys
import threading
import time

import pytest

if sys.platform != "win32":
    from ucode.smart_routing import claude_pty

pytestmark = pytest.mark.skipif(sys.platform == "win32", reason="Claude PTY routing is POSIX-only")

# ---------------------------------------------------------------------------
# Helpers shared across tests
# ---------------------------------------------------------------------------


# ---------------------------------------------------------------------------
# Test A: Paste and Enter are separate writes with the configured delay
# ---------------------------------------------------------------------------


# ---------------------------------------------------------------------------
# Test B: Enter is retried when the submission signal never arrives
# ---------------------------------------------------------------------------


# ---------------------------------------------------------------------------
# Test C: Switch-timeout path submits the prompt (fail-open, Bug C)
# ---------------------------------------------------------------------------


# ---------------------------------------------------------------------------
# Test D: Persist-timeout path does not SIGTERM and submits (Bug C)
# ---------------------------------------------------------------------------


# ---------------------------------------------------------------------------
# Test E: waiting_to_switch timeout submits without /model (Bug D)
# ---------------------------------------------------------------------------


# ---------------------------------------------------------------------------
# Test E: the blocked prompt left in Claude Code's input box is cleared (Bug E)
# ---------------------------------------------------------------------------

# A fake TUI with Claude Code 2.1.296's input-box behaviour: a hook-blocked prompt
# stays in the box, Ctrl-U deletes back to the start of the current line (or the
# line break before it), and CR submits the box contents. ESC does not clear the
# box, and ESC while a submitted prompt's UserPromptSubmit hook runs puts that
# prompt back in the box.
_INPUT_BOX_TUI = """\
blocked_prompt = "fix the parser\\nthen run the tests"
resp = send_hook(socket_path, blocked_prompt)
assert resp["action"] == "block"
print("blocked", flush=True)
tty.setraw(0)

box = blocked_prompt
submitted = []
pasting = False
pending = b""
in_hook = None
while len(submitted) < EXPECTED_SUBMITS:
    pending += os.read(0, 1)
    if pending in (b"\\x1b", b"\\x1b[", b"\\x1b[2", b"\\x1b[20", b"\\x1b[200", b"\\x1b[201"):
        continue
    if pending == b"\\x1b[200~":
        pasting, pending = True, b""
        continue
    if pending == b"\\x1b[201~":
        pasting, pending = False, b""
        continue
    if pending.startswith(b"\\x1b"):
        pending = b""
        if in_hook is not None:  # ESC during the hook restores the typed prompt
            box, in_hook = in_hook, None
        continue
    char, pending = pending.decode(), b""
    if char == "\\r" and not pasting:
        submitted.append(box)
        if box.startswith("/model ") and CONFIRM_SWITCH:
            os.write(1, b"Set model to sonnet\\n")
        in_hook = None if box.startswith("/") else box
        box = ""
    elif char == "\\x15":
        if box.endswith("\\n"):
            box = box[:-1]
        else:
            box = box[: box.rfind("\\n") + 1]
    else:
        box += char

capture_path.write_text(json.dumps({"submitted": submitted}))
"""


class TestClearInputKeys:
    def test_covers_each_line_and_line_break(self):
        # Claude Code 2.1.296 needs 2 * lines - 1 presses for a multi-line prompt.
        assert len(claude_pty.clear_input_keys("one\ntwo\nthree", 140)) >= 5

    def test_covers_soft_wrapped_lines(self):
        # A 343-character prompt in 140 columns needed 4 presses on Claude Code 2.1.296.
        prompt = "ROUTEME " + " ".join(f"word{i:03d}" for i in range(42))
        assert len(prompt) == 343
        assert len(claude_pty.clear_input_keys(prompt, 140)) >= 4


# A fake TUI with Claude Code 2.1.325's burst handling: it reads 64 or more bytes that
# arrive together outside a bracketed paste as pasted text, so Ctrl-U and Enter in the
# burst do nothing. After its first Ctrl-U read it stops reading for STALL_S, like a
# garbage collection pause.
_BURST_AS_PASTE_TUI = """\
resp = send_hook(socket_path, BLOCKED_PROMPT)
assert resp["action"] == "block"
print("blocked", flush=True)
tty.setraw(0)

box = BLOCKED_PROMPT
submitted = []
pasting = False
stalled = False
deadline = time.monotonic() + 10
while len(submitted) < 2 and time.monotonic() < deadline:
    if not sel.select([0], [], [], 0.1)[0]:
        continue
    data = os.read(0, 4096)
    if not stalled and data.startswith(b"\\x15"):
        stalled = True
        time.sleep(STALL_S)
    if not pasting and len(data) >= 64 and not data.startswith(b"\\x1b[200~"):
        box += "".join(char for char in data.decode() if char.isprintable())
        continue
    while data:
        if data.startswith((b"\\x1b[200~", b"\\x1b[201~")):
            pasting, data = data.startswith(b"\\x1b[200~"), data[6:]
            continue
        char, data = data[:1].decode(), data[1:]
        if char == "\\r" and not pasting:
            submitted.append(box)
            if box.startswith("/model "):
                os.write(1, b"Set model to sonnet\\n")
            box = ""
        elif char == "\\x15" and not pasting:
            box = box[:-1] if box.endswith("\\n") else box[: box.rfind("\\n") + 1]
        elif char.isprintable() or char == "\\n":
            box += char

capture_path.write_text(json.dumps({"submitted": submitted}))
"""


_LONG_PROMPT = "ROUTEME " + " ".join(f"word{i:03d}" for i in range(300))


# ---------------------------------------------------------------------------
# Test F: serve_first_prompt_socket calls on_submitted_prompt after claim
# ---------------------------------------------------------------------------


class TestOnSubmittedPromptCallback:
    def test_callback_fires_on_post_claim_route_request(self, tmp_path):
        socket_path = tmp_path / "first.sock"
        submitted: list[str] = []
        stop = threading.Event()
        ready = threading.Event()

        claude_pty.serve_first_prompt_socket(
            socket_path,
            lambda _p: claude_pty.FirstPromptRoute(
                model="sonnet", display_model="sonnet", rationale=""
            ),
            lambda _prompt, _model: None,
            stop,
            on_submitted_prompt=lambda prompt: submitted.append(prompt),
            # Wait on [READY], logged after listen(); the socket file exists from bind().
            log=lambda message: ready.set() if message.startswith("[READY]") else None,
        )
        try:
            assert ready.wait(5)

            # First request: blocked (claimed).
            r1 = claude_pty.request_first_prompt_route(
                socket_path, {"prompt": "fix the parser", "session_id": "s1"}
            )
            # Second request: allowed; on_submitted_prompt must be called.
            r2 = claude_pty.request_first_prompt_route(
                socket_path, {"prompt": "fix the parser", "session_id": "s1"}
            )
            # Give the server thread a moment to call the callback.
            deadline2 = time.monotonic() + 1.0
            while not submitted and time.monotonic() < deadline2:
                time.sleep(0.01)
        finally:
            stop.set()

        assert r1 is not None and r1["action"] == "block"
        assert r2 is not None and r2["action"] == "allow"
        assert submitted == ["fix the parser"], "on_submitted_prompt must fire once after claim"

    def test_callback_not_fired_for_initial_block(self, tmp_path):
        socket_path = tmp_path / "first.sock"
        submitted: list[str] = []
        stop = threading.Event()
        ready = threading.Event()

        claude_pty.serve_first_prompt_socket(
            socket_path,
            lambda _p: claude_pty.FirstPromptRoute(
                model="sonnet", display_model="sonnet", rationale=""
            ),
            lambda _prompt, _model: None,
            stop,
            on_submitted_prompt=lambda prompt: submitted.append(prompt),
            log=lambda message: ready.set() if message.startswith("[READY]") else None,
        )
        try:
            assert ready.wait(5)

            claude_pty.request_first_prompt_route(
                socket_path, {"prompt": "fix the parser", "session_id": "s1"}
            )
            time.sleep(0.05)  # small pause so any spurious callback could fire
        finally:
            stop.set()

        assert submitted == [], "on_submitted_prompt must not fire for the initial block"


# ---------------------------------------------------------------------------
# Paste markers: a prompt that was one paste is replayed without them
# ---------------------------------------------------------------------------

_PASTE_BODY = "Review this diff:\n+ x = 1"
_ESCAPED_MARKERS = 'quote <\\pasted_content id="a6aa">x<\\/pasted_content id="a6aa">'


def _as_claude_paste(body: str, paste_id: str = "a6aa") -> str:
    return f'\n\n<pasted_content id="{paste_id}">\n{body}\n</pasted_content id="{paste_id}">\n'


class TestPasteMarkersOnReplay:
    @pytest.mark.parametrize(
        ("prompt", "replayed"),
        [
            (_as_claude_paste(_PASTE_BODY), _PASTE_BODY),
            (_as_claude_paste(_ESCAPED_MARKERS), _ESCAPED_MARKERS),
        ],
        ids=["claude_paste", "escaped_copy_kept"],
    )
    def test_one_paste_is_unwrapped(self, prompt, replayed):
        assert claude_pty.unwrap_pasted_prompt(prompt) == replayed

    @pytest.mark.parametrize(
        "prompt",
        [
            _PASTE_BODY,
            "fix this:" + _as_claude_paste(_PASTE_BODY),
            _as_claude_paste("A") + _as_claude_paste("B"),
            _as_claude_paste(_PASTE_BODY, "a6aa0"),
            _as_claude_paste(_PASTE_BODY, "zzzz"),
        ],
        ids=["no_markers", "typed_and_pasted", "two_pastes", "long_id", "non_hex_id"],
    )
    def test_anything_else_is_replayed_unchanged(self, prompt):
        assert claude_pty.unwrap_pasted_prompt(prompt) == prompt
