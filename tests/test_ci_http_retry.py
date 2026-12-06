"""Component checks for the shared CI DNS-retry helper."""

import socket
import urllib.error

import pytest

from scripts import ci_http_retry


@pytest.mark.parametrize(
    "failure",
    [
        urllib.error.HTTPError("https://workspace.example", 503, "failed", {}, None),
        urllib.error.URLError(TimeoutError("timed out")),
        # A permanent resolver misconfiguration stays fatal, as in is_transient_transport.
        urllib.error.URLError(socket.gaierror(socket.EAI_FAIL, "lookup failed")),
    ],
)
def test_non_dns_failures_are_not_retried(failure):
    calls = []

    def request():
        calls.append(1)
        raise failure

    with pytest.raises(urllib.error.URLError):
        ci_http_retry.retry_on_dns_failure(request)
    assert len(calls) == 1
