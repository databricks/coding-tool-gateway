"""Print a fresh Databricks M2M access token for Claude Desktop's credential helper.

UG runs this through DATABRICKS_BEARER_COMMAND on every token fetch, so the long Cowork
tasks never outlive the one-hour service-principal token.
"""

import base64
import errno
import http.client
import json
import os
import queue
import socket
import ssl
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request

ATTEMPTS = 3
TOTAL_TIMEOUT = 12.0
ATTEMPT_TIMEOUT = 4.0


class TokenRequestError(Exception):
    pass


def _is_transient_transport(error):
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


def _error_detail(error):
    if isinstance(error, urllib.error.HTTPError):
        return f"HTTPError (HTTP {error.code})"
    if isinstance(error, urllib.error.URLError):
        return f"URLError ({type(error.reason).__name__})"
    return type(error).__name__


def _fetch_token(request, deadline, progress):
    detail = "TimeoutError (deadline)"
    for attempt in range(1, ATTEMPTS + 1):
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            break
        progress[0] = attempt
        try:
            with urllib.request.urlopen(
                request, timeout=min(ATTEMPT_TIMEOUT, remaining)
            ) as response:
                return json.load(response)["access_token"]
        except urllib.error.HTTPError as error:
            retry = error.code in (502, 503, 504)
            detail = _error_detail(error)
            error.close()
        except (
            urllib.error.URLError,
            OSError,
            http.client.IncompleteRead,
        ) as error:
            retry = _is_transient_transport(error)
            detail = _error_detail(error)
        if not retry or attempt == ATTEMPTS:
            raise TokenRequestError(
                f"Token request failed after {attempt} attempt(s): {detail}"
            ) from None
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            break
        time.sleep(min(0.5 * 2 ** (attempt - 1), remaining))
    raise TokenRequestError(
        f"Token request failed after {progress[0]} attempt(s): {detail}"
    ) from None


def main():
    deadline = time.monotonic() + TOTAL_TIMEOUT
    workspace = os.environ["UCODE_TEST_WORKSPACE"].rstrip("/")
    credentials = f"{os.environ['DATABRICKS_CLIENT_ID']}:{os.environ['DATABRICKS_CLIENT_SECRET']}"
    request = urllib.request.Request(
        f"{workspace}/oidc/v1/token",
        data=urllib.parse.urlencode(
            {"grant_type": "client_credentials", "scope": "all-apis"}
        ).encode(),
        headers={"Authorization": f"Basic {base64.b64encode(credentials.encode()).decode()}"},
    )
    progress = [0]
    result = queue.Queue(maxsize=1)

    def fetch():
        try:
            result.put((True, _fetch_token(request, deadline, progress)))
        except TokenRequestError as error:
            result.put((False, str(error)))
        except Exception as error:
            # Unexpected failures can also contain credentials in their messages.
            result.put(
                (
                    False,
                    f"Token request failed after {progress[0]} attempt(s): {type(error).__name__}",
                )
            )

    # urllib's socket timeout does not bound DNS or a peer that trickles bytes.
    worker = threading.Thread(target=fetch, daemon=True)
    worker.start()
    worker.join(max(0, deadline - time.monotonic()))
    if worker.is_alive():
        print(
            f"Token request failed after {progress[0]} attempt(s): TimeoutError (deadline)",
            file=sys.stderr,
        )
        return 1
    success, value = result.get_nowait()
    if success:
        print(value)
        return
    print(value, file=sys.stderr)
    return 1


if __name__ == "__main__":
    sys.exit(main())
