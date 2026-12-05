"""Component checks for the shared CI DNS-retry helpers."""

import socket
import ssl
import urllib.error

import pytest

from scripts import ci_http_retry


def test_retry_recovers_after_dns_failure_with_bounded_backoff(monkeypatch):
    calls, waits = [], []
    monkeypatch.setattr(ci_http_retry.time, "sleep", waits.append)

    def request():
        calls.append(1)
        if len(calls) < 3:
            raise urllib.error.URLError(socket.gaierror(socket.EAI_NONAME, "lookup failed"))
        return "minted"

    assert ci_http_retry.retry_on_dns_failure(request) == "minted"
    assert len(calls) == 3
    assert waits == [2, 4]


def test_retry_exhausts_after_three_dns_failures(monkeypatch):
    calls = []
    monkeypatch.setattr(ci_http_retry.time, "sleep", lambda seconds: None)
    failure = urllib.error.URLError(socket.gaierror(socket.EAI_AGAIN, "lookup failed"))

    def request():
        calls.append(1)
        raise failure

    with pytest.raises(urllib.error.URLError) as raised:
        ci_http_retry.retry_on_dns_failure(request)
    assert raised.value is failure
    assert len(calls) == 3


@pytest.mark.parametrize(
    "failure",
    [
        urllib.error.HTTPError("https://workspace.example", 503, "failed", {}, None),
        urllib.error.URLError(TimeoutError("timed out")),
        urllib.error.URLError(ssl.SSLEOFError("EOF")),
        urllib.error.URLError("response dropped"),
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


@pytest.mark.parametrize("errno_name", ["EAI_AGAIN", "EAI_NONAME"])
def test_resolver_outages_are_transient_transport_failures(errno_name):
    failure = urllib.error.URLError(socket.gaierror(getattr(socket, errno_name), "lookup failed"))
    assert ci_http_retry.is_transient_transport(failure)


def test_permanent_resolver_misconfiguration_stays_fatal():
    failure = urllib.error.URLError(socket.gaierror(socket.EAI_FAIL, "lookup failed"))
    assert not ci_http_retry.is_transient_transport(failure)
