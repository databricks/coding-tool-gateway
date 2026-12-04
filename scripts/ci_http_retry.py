"""Classify transient network errors for CI authentication helpers."""

import errno
import http.client
import socket
import ssl
import urllib.error


def is_transient_transport(error):
    reason = error.reason if isinstance(error, urllib.error.URLError) else error
    if isinstance(reason, ssl.SSLCertVerificationError):
        return False
    if isinstance(reason, socket.gaierror):
        return reason.errno == socket.EAI_AGAIN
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
