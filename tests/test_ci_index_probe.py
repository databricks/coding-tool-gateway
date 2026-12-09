import json
import os
import socket
import threading

import pytest

from scripts.ci_index_probe import capture


@pytest.mark.parametrize("scheme", ["http", "https"])
def test_connection_artifact_distinguishes_tcp_from_tls_without_credentials(tmp_path, scheme):
    with socket.socket() as server:
        server.bind(("127.0.0.1", 0))
        server.listen()

        def accept():
            connection, _ = server.accept()
            connection.close()

        worker = threading.Thread(target=accept, daemon=True)
        worker.start()
        capture(
            f"{scheme}://user:password@127.0.0.1:{server.getsockname()[1]}/private?token=secret",
            tmp_path,
            env={**os.environ, "HTTPS_PROXY": "http://user:proxy-secret@localhost:1"},
            shard="2/3",
        )
        worker.join(timeout=5)
        assert not worker.is_alive()

    artifact = (tmp_path / "index-connection.log").read_text()
    assert all(secret not in artifact for secret in ("password", "private", "secret", "user:"))
    events = [json.loads(line) for line in artifact.splitlines()]
    assert events[0]["host"] == "127.0.0.1"
    assert events[0]["proxy_configured"] is True
    assert events[0]["probe_route"] == "direct"
    assert events[0]["shard"] == "2/3"
    assert any(event.get("outcome") == "success" and event["stage"] == "dns" for event in events)
    assert any(event.get("outcome") == "success" and event["stage"] == "tcp" for event in events)
    if scheme == "https":
        assert events[-1]["stage"] == "tls"
        assert events[-1]["outcome"] == "failure"
    else:
        assert not any(event["stage"] == "tls" for event in events)


def test_refused_connection_is_retained(tmp_path):
    with socket.socket() as server:
        server.bind(("127.0.0.1", 0))
        capture(
            f"http://127.0.0.1:{server.getsockname()[1]}",
            tmp_path,
            env=os.environ.copy(),
            shard="1/3",
        )
    events = [
        json.loads(line) for line in (tmp_path / "index-connection.log").read_text().splitlines()
    ]
    assert events[-1]["stage"] == "tcp"
    assert events[-1]["outcome"] == "failure"
    assert events[-1]["error"] == "ConnectionRefusedError"


def test_invalid_index_or_unwritable_artifact_does_not_replace_original_failure(tmp_path):
    capture("https://localhost:invalid/", tmp_path, env={}, shard="unsharded")
    capture("file:///private/secret", tmp_path, env={}, shard="unsharded")
    capture("https://localhost/", tmp_path / "missing", env={}, shard="unsharded")
