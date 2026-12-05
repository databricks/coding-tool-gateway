import runpy
import socket
from pathlib import Path

import pytest

PAT_SCRIPT = Path(__file__).resolve().parents[1] / "scripts/cowork-inference/desktop-pat.py"


@pytest.mark.parametrize("dns_error", [socket.EAI_NONAME, socket.EAI_AGAIN])
def test_desktop_pat_revoke_retries_dns_failures(monkeypatch, tmp_path, dns_error):
    pat = runpy.run_path(str(PAT_SCRIPT))
    calls = []

    def request(path, payload, **kwargs):
        calls.append((path, payload))
        if len(calls) == 1:
            raise pat["urllib"].error.URLError(socket.gaierror(dns_error, "DNS failure"))
        return {}

    monkeypatch.setitem(pat["revoke"].__globals__, "call", request)
    monkeypatch.setattr(pat["time"], "sleep", lambda seconds: None)
    state = tmp_path / "pat-id"
    state.write_text("token-1")
    pat["revoke"](state)
    assert calls == [("/api/2.0/token/delete", {"token_id": "token-1"})] * 2
    assert not state.exists()


def test_desktop_pat_revoke_fails_and_keeps_state_after_persistent_dns_errors(
    monkeypatch, tmp_path
):
    pat = runpy.run_path(str(PAT_SCRIPT))
    calls = []

    def request(path, payload, **kwargs):
        calls.append((path, payload))
        raise pat["urllib"].error.URLError(socket.gaierror(socket.EAI_NONAME, "DNS failure"))

    monkeypatch.setitem(pat["revoke"].__globals__, "call", request)
    monkeypatch.setattr(pat["time"], "sleep", lambda seconds: None)
    state = tmp_path / "pat-id"
    state.write_text("token-1")
    with pytest.raises(RuntimeError, match=r"3 attempt\(s\): URLError \(gaierror\)"):
        pat["revoke"](state)
    assert calls == [("/api/2.0/token/delete", {"token_id": "token-1"})] * 3
    assert state.read_text() == "token-1"
