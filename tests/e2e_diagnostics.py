"""Redact launch failure reports before pytest displays rerun tracebacks."""

from __future__ import annotations

import json
import os
import re

import pytest

from tests.integration.utils.harness import redact_text

_SECRET_NAME = re.compile(r"(?:token|secret|password|bearer|api[_-]?key|authorization)", re.I)
_SECRET_FIELD = re.compile(
    r"(?i)(\b(?:authorization|[\w-]*(?:token|secret|password|api[_-]?key))[\"']?\s*[:=]\s*[\"']?)(?:bearer\s+)?[^\s,\"'}]+"
)


def sanitize(text: str, env: dict[str, str], extra_secrets: tuple[str, ...] = ()) -> str:
    values = [v for k, v in env.items() if _SECRET_NAME.search(k) and v and v.strip()]
    values.extend(v for v in extra_secrets if isinstance(v, str) and v and v.strip())
    variants = {
        variant
        for value in values
        for variant in (value, json.dumps(value)[1:-1], repr(value)[1:-1])
    }
    for secret in sorted(variants, key=len, reverse=True):
        text = text.replace(secret, "<redacted>")
    text = _SECRET_FIELD.sub(r"\1<redacted>", redact_text(text, env))
    return re.sub(r"(?i)\bBearer\s+[^\s,\"'}]+", "Bearer <redacted>", text)


@pytest.hookimpl(hookwrapper=True)
def pytest_runtest_makereport(item, call):
    result = yield
    report = result.get_result()
    if report.failed:
        env = dict(os.environ)
        token = item.funcargs.get("e2e_token", "")
        extra = (token,) if isinstance(token, str) else ()
        details = str(report.longrepr)
        for name, content in report.sections:
            details += f"\n--- {name} ---\n{content}"
        report.longrepr = sanitize(details, env, extra)
        report.sections = [
            (name, sanitize(content, env, extra)) for name, content in report.sections
        ]
