"""Package-probe diagnostics expose fixed phases, never arbitrary stderr."""

import subprocess
import sys

import pytest

from ucode.agents.desktop.claude import _desktop_package_probe_phase


@pytest.mark.parametrize(
    ("stderr", "expected"),
    [
        (None, "not-observed"),
        ("", "not-observed"),
        ("unrelated sensitive error", "not-observed"),
        ("UG_DESKTOP_PROBE_PHASE=unrecognized-sensitive-value", "not-observed"),
        ("prefix UG_DESKTOP_PROBE_PHASE=query-packages", "not-observed"),
        ("UG_DESKTOP_PROBE_PHASE=query-packages suffix", "not-observed"),
        ("UG_DESKTOP_PROBE_PHASE=query-packages\r\n", "query-packages"),
        ("UG_DESKTOP_PROBE_PHASE=query-manifest\n", "query-manifest"),
        (b"UG_DESKTOP_PROBE_PHASE=check-executable\r\n", "check-executable"),
        (
            b"UG_DESKTOP_PROBE_PHASE=query-packages\r\n"
            b"UG_DESKTOP_PROBE_PHASE=query-manifest\r\nprivate-\xff-value",
            "query-manifest",
        ),
    ],
)
def test_probe_phase_is_bounded_and_uses_last_observed_marker(stderr, expected):
    assert _desktop_package_probe_phase(stderr) == expected


def test_probe_phase_survives_real_subprocess_timeout():
    with pytest.raises(subprocess.TimeoutExpired) as captured:
        subprocess.run(
            [
                sys.executable,
                "-c",
                "import sys, time; "
                "print('UG_DESKTOP_PROBE_PHASE=query-manifest', file=sys.stderr, flush=True); "
                "time.sleep(30)",
            ],
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            timeout=5,
            check=False,
        )
    assert _desktop_package_probe_phase(captured.value.stderr) == "query-manifest"
