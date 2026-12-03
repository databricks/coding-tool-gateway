"""Redact launch failure reports before pytest displays rerun tracebacks.

Redaction covers values of environment variables whose names look
secret-bearing (bounded length, non-numeric), explicitly passed secrets,
common credential fields, Bearer values, and full Authorization values.
Unlabelled secrets in agent output cannot be recognized in general; review
failures before sharing logs.
"""

from __future__ import annotations

import json
import os
import re

import pytest

from tests.integration.utils.harness import ANSI, redact_text

# Short or all-numeric env values (TTLs, flags, ids) are not credentials;
# redacting them would erase the rc/case-id diagnostics around them.
_MIN_SECRET_VALUE_LEN = 8

_SECRET_NAME = re.compile(r"(?:token|secret|password|bearer|api[_-]?key|authorization)", re.I)
_SECRET_FIELD_QUOTED = re.compile(
    r"(?i)(\b(?:authorization|[\w-]*(?:token|secret|password|api[_-]?key))[\"']?\s*[:=]\s*)"
    r"(\"(?:[^\"\\]|\\.)*\"|'[^']*')"
)
_SECRET_FIELD = re.compile(
    r"(?i)(\b(?:authorization|[\w-]*(?:token|secret|password|api[_-]?key))[\"']?\s*[:=]\s*[\"']?)(?:bearer\s+)?[^\s,\"'}]+"
)
# An Authorization value carries a scheme plus the credential, so redact both.
_AUTHORIZATION_VALUE = re.compile(
    r"(?i)(\bauthorization[\"']?[ \t]*[:=][ \t]*[\"']?)(?:bearer[ \t]+)?[^\s,\"'}]+(?:[ \t]+[^\s,\"'}]+)*"
)


def sanitize(text: str, env: dict[str, str], extra_secrets: tuple[str, ...] = ()) -> str:
    # Strip ANSI first: escapes can split a credential into pieces that would
    # otherwise survive every replacement below.
    text = ANSI.sub("", text)
    values = [
        value.strip()
        for name, value in env.items()
        if _SECRET_NAME.search(name)
        and len(value.strip()) >= _MIN_SECRET_VALUE_LEN
        and not value.strip().isdigit()
    ]
    values.extend(v.strip() for v in extra_secrets if isinstance(v, str) and v.strip())
    variants = {
        variant
        for value in values
        for variant in (value, json.dumps(value)[1:-1], repr(value)[1:-1])
    }
    for secret in sorted(variants, key=len, reverse=True):
        text = text.replace(secret, "<redacted>")
    text = redact_text(text, env)
    text = _AUTHORIZATION_VALUE.sub(r"\1<redacted>", text)
    text = _SECRET_FIELD_QUOTED.sub(r"\1<redacted>", text)
    text = _SECRET_FIELD.sub(r"\1<redacted>", text)
    return re.sub(r"(?i)\bBearer\s+[^\s,\"'}]+", "Bearer <redacted>", text)


def _sanitize_traceback(traceback_repr, env: dict[str, str], extra: tuple[str, ...]):
    for entry in getattr(traceback_repr, "reprentries", None) or []:
        if isinstance(getattr(entry, "lines", None), (list, tuple)):
            entry.lines = [sanitize(line, env, extra) for line in entry.lines]
        locals_repr = getattr(entry, "reprlocals", None)
        if isinstance(getattr(locals_repr, "lines", None), (list, tuple)):
            locals_repr.lines = [sanitize(line, env, extra) for line in locals_repr.lines]
        funcargs = getattr(entry, "reprfuncargs", None)
        if isinstance(getattr(funcargs, "args", None), (list, tuple)):
            funcargs.args = [
                (name, sanitize(str(value), env, extra)) for name, value in funcargs.args
            ]
    if isinstance(getattr(traceback_repr, "extraline", None), str):
        traceback_repr.extraline = sanitize(traceback_repr.extraline, env, extra)


def _sanitize_crash(crash, env: dict[str, str], extra: tuple[str, ...]):
    if isinstance(getattr(crash, "message", None), str):
        crash.message = sanitize(crash.message, env, extra)


def _sanitize_longrepr(longrepr, env: dict[str, str], extra: tuple[str, ...]):
    """Redact a failure report in place when possible.

    Preserving the report object keeps structured metadata such as reprcrash
    intact for rerun matching and short summaries; string longreprs are
    replaced by their sanitized copy.
    """
    if isinstance(longrepr, str):
        return sanitize(longrepr, env, extra)
    if isinstance(longrepr, tuple) and len(longrepr) == 3 and isinstance(longrepr[2], str):
        return (longrepr[0], longrepr[1], sanitize(longrepr[2], env, extra))
    # Chained exceptions keep their own traceback and crash per link.
    chain = getattr(longrepr, "chain", None)
    if isinstance(chain, list):
        sanitized_chain = []
        for chain_traceback, chain_crash, description in chain:
            _sanitize_crash(chain_crash, env, extra)
            _sanitize_traceback(chain_traceback, env, extra)
            sanitized_chain.append(
                (
                    chain_traceback,
                    chain_crash,
                    sanitize(description, env, extra)
                    if isinstance(description, str)
                    else description,
                )
            )
        longrepr.chain = sanitized_chain
    _sanitize_crash(getattr(longrepr, "reprcrash", None), env, extra)
    _sanitize_traceback(getattr(longrepr, "reprtraceback", None), env, extra)
    sections = getattr(longrepr, "sections", None)
    if isinstance(sections, list):
        longrepr.sections = [
            (name, sanitize(content, env, extra), sep) for name, content, sep in sections
        ]
    return longrepr


@pytest.hookimpl(hookwrapper=True)
def pytest_runtest_makereport(item, call):
    result = yield
    report = result.get_result()
    if not report.failed:
        return
    # Scope to the e2e launch suite so other failing tests keep their raw
    # reports; UG_E2E_DIAGNOSTICS opts in this plugin's subprocess tests.
    if (
        getattr(item, "path", None) is None or item.path.name != "test_e2e.py"
    ) and not os.environ.get("UG_E2E_DIAGNOSTICS"):
        return
    env = dict(os.environ)
    token = item.funcargs.get("e2e_token", "")
    extra = (token,) if isinstance(token, str) else ()
    report.sections = [(name, sanitize(content, env, extra)) for name, content in report.sections]
    report.longrepr = _sanitize_longrepr(report.longrepr, env, extra)
    if not report.sections:
        return
    # pytest prints longrepr and then report.sections for a final failure, and
    # pytest-rerunfailures prints only longrepr for a rerun, so moving the
    # streams into longrepr shows each of them once in both places.
    repr_sections = getattr(report.longrepr, "sections", None)
    if isinstance(repr_sections, list):
        repr_sections.extend((name, content, "-") for name, content in report.sections)
    elif isinstance(report.longrepr, str):
        report.longrepr += "".join(
            f"\n--- {name} ---\n{content}" for name, content in report.sections
        )
    report.sections = []
