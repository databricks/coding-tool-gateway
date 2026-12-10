import json
import runpy
import socket
import sys
from pathlib import Path

import pytest

PAT_SCRIPT = Path(__file__).resolve().parents[1] / "scripts/cowork-inference/desktop-pat.py"
STATUS_SCRIPT = (
    Path(__file__).resolve().parents[1] / "scripts/cowork-inference/desktop-pat-status.py"
)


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


@pytest.mark.parametrize(("dns_error", "attempts"), [(socket.EAI_NONAME, 3), (socket.EAI_FAIL, 1)])
def test_desktop_pat_revoke_fails_and_keeps_state_on_dns_errors(
    monkeypatch, tmp_path, dns_error, attempts
):
    pat = runpy.run_path(str(PAT_SCRIPT))
    calls = []

    def request(path, payload, **kwargs):
        calls.append((path, payload))
        raise pat["urllib"].error.URLError(socket.gaierror(dns_error, "DNS failure"))

    monkeypatch.setitem(pat["revoke"].__globals__, "call", request)
    monkeypatch.setattr(pat["time"], "sleep", lambda seconds: None)
    state = tmp_path / "pat-id"
    state.write_text("token-1")
    with pytest.raises(RuntimeError, match=rf"{attempts} attempt\(s\): URLError \(gaierror\)"):
        pat["revoke"](state)
    assert calls == [("/api/2.0/token/delete", {"token_id": "token-1"})] * attempts
    assert state.read_text() == "token-1"


def test_desktop_pat_workflow_status_confirms_revocation_without_identifiers(monkeypatch, tmp_path):
    pat = runpy.run_path(str(PAT_SCRIPT))
    monkeypatch.setenv("UCODE_TEST_WORKSPACE", "https://workspace.example")
    monkeypatch.setenv("DATABRICKS_BEARER", "private-bearer-value")
    state = tmp_path / "token-id"
    state.write_text("private-token-id")
    status_file = tmp_path / "status.json"
    output_file = tmp_path / "github-output"
    calls = []

    def request(path, payload, **kwargs):
        calls.append((path, payload))
        return {}

    monkeypatch.setitem(pat["revoke"].__globals__, "call", request)
    monkeypatch.setenv("GITHUB_OUTPUT", str(output_file))
    monkeypatch.setattr(
        sys,
        "argv",
        [str(PAT_SCRIPT), "revoke", "--state", str(state), "--status-file", str(status_file)],
    )
    assert pat["main"]() is None

    assert json.loads(status_file.read_text()) == {
        "schemaVersion": 1,
        "status": "confirmed",
        "reason": None,
    }
    assert output_file.read_text() == "status_saved=true\n"
    assert calls == [("/api/2.0/token/delete", {"token_id": "private-token-id"})]
    assert not state.exists()
    artifact = status_file.read_text()
    assert "private-token-id" not in artifact
    assert "private-token" not in artifact
    assert "workspace.example" not in artifact
    assert "private-bearer-value" not in artifact


def test_desktop_pat_workflow_status_marks_network_failure_unconfirmed(monkeypatch, tmp_path):
    pat = runpy.run_path(str(PAT_SCRIPT))
    state = tmp_path / "token-id"
    state.write_text("private-token-id")
    status_file = tmp_path / "status.json"

    def request(*args, **kwargs):
        raise pat["urllib"].error.URLError(socket.gaierror(socket.EAI_AGAIN, "offline"))

    monkeypatch.setitem(pat["revoke"].__globals__, "call", request)
    monkeypatch.setattr(pat["time"], "sleep", lambda seconds: None)
    record, saved = pat["revoke_for_workflow"](state, status_file)

    assert record == {
        "schemaVersion": 1,
        "status": "unconfirmed",
        "reason": "cleanup_failed",
    }
    assert saved
    assert state.read_text() == "private-token-id"
    assert "private-token-id" not in status_file.read_text()
    assert "offline" not in status_file.read_text()


def test_desktop_pat_revoke_status_mode_does_not_raise_on_cleanup_failure(
    monkeypatch, tmp_path, capsys
):
    pat = runpy.run_path(str(PAT_SCRIPT))
    state = tmp_path / "token-id"
    state.write_text("private-token-id")
    status_file = tmp_path / "status.json"
    output_file = tmp_path / "github-output"

    def request(*args, **kwargs):
        raise pat["urllib"].error.URLError(socket.gaierror(socket.EAI_AGAIN, "offline"))

    monkeypatch.setitem(pat["revoke"].__globals__, "call", request)
    monkeypatch.setattr(pat["time"], "sleep", lambda seconds: None)
    monkeypatch.setenv("GITHUB_OUTPUT", str(output_file))
    monkeypatch.setattr(
        sys,
        "argv",
        [str(PAT_SCRIPT), "revoke", "--state", str(state), "--status-file", str(status_file)],
    )

    assert pat["main"]() is None
    assert json.loads(status_file.read_text())["status"] == "unconfirmed"
    assert output_file.read_text() == "status_saved=true\n"
    assert "Desktop PAT cleanup status: unconfirmed" in capsys.readouterr().out
    assert state.read_text() == "private-token-id"


def test_desktop_pat_workflow_status_without_token_record_is_unknown(tmp_path):
    pat = runpy.run_path(str(PAT_SCRIPT))
    reporter = runpy.run_path(str(STATUS_SCRIPT))
    status_file = tmp_path / "status.json"
    record, saved = pat["revoke_for_workflow"](tmp_path / "missing-token-id", status_file)

    assert record == {
        "schemaVersion": 1,
        "status": "no-record",
        "reason": "token_id_record_missing",
    }
    assert saved
    assert "whether a token exists is unknown" in reporter["summary"](record["status"])


@pytest.mark.parametrize(
    ("record", "expected_status", "expected_detail", "warns"),
    [
        (
            {
                "schemaVersion": 1,
                "status": "confirmed",
                "reason": None,
            },
            "confirmed",
            "Revocation was confirmed.",
            False,
        ),
        (
            {
                "schemaVersion": 1,
                "status": "unconfirmed",
                "reason": "cleanup_failed",
            },
            "unconfirmed",
            "the token may remain active",
            True,
        ),
        (
            {
                "schemaVersion": 1,
                "status": "no-record",
                "reason": "token_id_record_missing",
            },
            "no-record",
            "whether a token exists is unknown",
            True,
        ),
    ],
)
def test_desktop_pat_status_report_writes_advisory_summary(
    monkeypatch, tmp_path, capsys, record, expected_status, expected_detail, warns
):
    reporter = runpy.run_path(str(STATUS_SCRIPT))
    status_file = tmp_path / "status.json"
    status_file.write_text(json.dumps(record))
    summary_file = tmp_path / "summary.md"
    monkeypatch.setenv("GITHUB_STEP_SUMMARY", str(summary_file))
    monkeypatch.setattr(sys, "argv", [str(STATUS_SCRIPT), str(status_file), "true"])

    assert reporter["main"]() == 0

    output = capsys.readouterr().out
    summary_text = summary_file.read_text()
    assert f"Status: **{expected_status}**" in summary_text
    assert expected_detail in summary_text
    assert ("::warning::" in output) is warns


@pytest.mark.parametrize(
    "record",
    [
        None,
        {
            "schemaVersion": 2,
            "status": "confirmed",
            "reason": None,
        },
        {
            "schemaVersion": 1,
            "status": "confirmed",
            "reason": None,
            "token_id": "private-token-id",
            "host": "workspace.example",
        },
        {
            "schemaVersion": 1,
            "status": [],
            "reason": [],
        },
    ],
)
def test_desktop_pat_status_report_warns_on_missing_or_invalid_record(
    monkeypatch, tmp_path, capsys, record
):
    reporter = runpy.run_path(str(STATUS_SCRIPT))
    status_file = tmp_path / "status.json"
    if record is not None:
        status_file.write_text(json.dumps(record))
    summary_file = tmp_path / "summary.md"
    monkeypatch.setenv("GITHUB_STEP_SUMMARY", str(summary_file))
    monkeypatch.setattr(sys, "argv", [str(STATUS_SCRIPT), str(status_file), "true"])

    assert reporter["main"]() == 0

    output = capsys.readouterr().out
    summary_text = summary_file.read_text()
    assert "Status: **unknown**" in summary_text
    assert "revocation state is unknown" in summary_text
    assert "::warning::" in output
    assert "private-token-id" not in output + summary_text
    assert "workspace.example" not in output + summary_text


def test_desktop_pat_status_report_rejects_duplicate_json_keys(monkeypatch, tmp_path, capsys):
    reporter = runpy.run_path(str(STATUS_SCRIPT))
    status_file = tmp_path / "status.json"
    status_file.write_text(
        '{"schemaVersion":1,"status":"unconfirmed","status":"confirmed","reason":null}'
    )
    summary_file = tmp_path / "summary.md"
    monkeypatch.setenv("GITHUB_STEP_SUMMARY", str(summary_file))
    monkeypatch.setattr(sys, "argv", [str(STATUS_SCRIPT), str(status_file), "true"])

    assert reporter["main"]() == 0

    output = capsys.readouterr().out
    summary_text = summary_file.read_text()
    assert "Status: **unknown**" in summary_text
    assert "Revocation was confirmed" not in summary_text
    assert "::warning::" in output


def test_desktop_pat_status_report_rejects_stale_confirmation_after_write_failures(
    monkeypatch, tmp_path, capsys
):
    pat = runpy.run_path(str(PAT_SCRIPT))
    reporter = runpy.run_path(str(STATUS_SCRIPT))
    state = tmp_path / "token-id"
    state.write_text("fixture-token-id")
    status_file = tmp_path / "status.json"
    status_file.write_text(
        json.dumps(
            {
                "schemaVersion": 1,
                "status": "confirmed",
                "reason": None,
            }
        )
    )
    status_file.with_name(status_file.name + ".tmp").mkdir()

    def denied(*args, **kwargs):
        return_error = pat["urllib"].error.HTTPError(
            "https://fixture.invalid", 403, "fixture", {}, None
        )
        raise return_error

    monkeypatch.setitem(pat["revoke"].__globals__, "call", denied)
    output_file = tmp_path / "github-output"
    monkeypatch.setenv("GITHUB_OUTPUT", str(output_file))
    monkeypatch.setattr(
        sys,
        "argv",
        [str(PAT_SCRIPT), "revoke", "--state", str(state), "--status-file", str(status_file)],
    )
    assert pat["main"]() is None

    current = json.loads(status_file.read_text())
    saved_output = output_file.read_text()
    assert current["status"] == "confirmed"
    assert saved_output == "status_saved=false\n"
    assert state.exists()
    assert reporter["read_status"](status_file, "false") == "unknown"

    summary_file = tmp_path / "summary.md"
    monkeypatch.setenv("GITHUB_STEP_SUMMARY", str(summary_file))
    monkeypatch.setattr(sys, "argv", [str(STATUS_SCRIPT), str(status_file), "false"])
    assert reporter["main"]() == 0

    output = capsys.readouterr().out
    summary_text = summary_file.read_text()
    assert "Status: **unknown**" in summary_text
    assert "Revocation was confirmed" not in summary_text
    assert "::warning::" in output
    assert "fixture-token-id" not in output + summary_text


def test_desktop_pat_status_report_rejects_unacknowledged_current_write(
    monkeypatch, tmp_path, capsys
):
    pat = runpy.run_path(str(PAT_SCRIPT))
    reporter = runpy.run_path(str(STATUS_SCRIPT))
    state = tmp_path / "token-id"
    state.write_text("fixture-token-id")
    status_file = tmp_path / "status.json"
    output_directory = tmp_path / "github-output"
    output_directory.mkdir()

    monkeypatch.setitem(pat["revoke"].__globals__, "call", lambda *args, **kwargs: {})
    monkeypatch.setenv("GITHUB_OUTPUT", str(output_directory))
    monkeypatch.setattr(
        sys,
        "argv",
        [str(PAT_SCRIPT), "revoke", "--state", str(state), "--status-file", str(status_file)],
    )
    assert pat["main"]() is None
    assert json.loads(status_file.read_text())["status"] == "confirmed"
    assert not state.exists()

    summary_file = tmp_path / "summary.md"
    monkeypatch.setenv("GITHUB_STEP_SUMMARY", str(summary_file))
    monkeypatch.setattr(sys, "argv", [str(STATUS_SCRIPT), str(status_file)])
    assert reporter["main"]() == 0

    output = capsys.readouterr().out
    summary_text = summary_file.read_text()
    assert "Status: **unknown**" in summary_text
    assert "Revocation was confirmed" not in summary_text
    assert "::warning::" in output
    assert "fixture-token-id" not in output + summary_text


@pytest.mark.parametrize("status_saved", [None, "", "false"])
def test_desktop_pat_status_report_requires_current_write_acknowledgment(
    monkeypatch, tmp_path, capsys, status_saved
):
    reporter = runpy.run_path(str(STATUS_SCRIPT))
    status_file = tmp_path / "status.json"
    status_file.write_text(json.dumps({"schemaVersion": 1, "status": "confirmed", "reason": None}))
    summary_file = tmp_path / "summary.md"
    monkeypatch.setenv("GITHUB_STEP_SUMMARY", str(summary_file))
    argv = [str(STATUS_SCRIPT), str(status_file)]
    if status_saved is not None:
        argv.append(status_saved)
    monkeypatch.setattr(sys, "argv", argv)

    assert reporter["main"]() == 0

    output = capsys.readouterr().out
    summary_text = summary_file.read_text()
    assert "Status: **unknown**" in summary_text
    assert "Revocation was confirmed" not in summary_text
    assert "::warning::" in output
