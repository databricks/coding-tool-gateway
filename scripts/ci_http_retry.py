"""Classify transient network errors for CI authentication helpers."""

import errno
import http.client
import socket
import ssl
import time
import urllib.error


def is_transient_transport(error):
    reason = error.reason if isinstance(error, urllib.error.URLError) else error
    if isinstance(reason, ssl.SSLCertVerificationError):
        return False
    if isinstance(reason, socket.gaierror):
        # Runner DNS outages surface as EAI_NONAME as often as the retryable EAI_AGAIN.
        return reason.errno in (socket.EAI_AGAIN, socket.EAI_NONAME)
    if isinstance(reason, (ConnectionError, TimeoutError, ssl.SSLError)):
        return True
    if isinstance(reason, http.client.IncompleteRead):
        return True
    return isinstance(reason, OSError) and reason.errno in (
        errno.ENETUNREACH,
        errno.EHOSTUNREACH,
        errno.ENETDOWN,
        errno.ETIMEDOUT,
    )


DNS_CREATE_ATTEMPTS = 3


def is_dns_resolution_failure(error):
    reason = error.reason if isinstance(error, urllib.error.URLError) else error
    return isinstance(reason, socket.gaierror)


def retry_on_dns_failure(call, attempts=DNS_CREATE_ATTEMPTS):
    """Run a token-minting `call`, retrying only DNS-resolution failures.

    A DNS failure precedes the request, so nothing was minted yet; every other
    failure may have created a token and stays fatal. Bounded to `attempts` with
    2s/4s backoff.
    """
    for attempt in range(1, attempts + 1):
        try:
            return call()
        except urllib.error.URLError as error:
            if not is_dns_resolution_failure(error) or attempt == attempts:
                raise
            time.sleep(2 * attempt)
