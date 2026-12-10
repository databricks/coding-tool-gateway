"""Shared environment flag parsing."""

import os
from collections.abc import Mapping

from ucode.constants import TRUE_ENV_VALUES, UCODE_DISPATCH_ACTIVE_ENV


def env_bool(name: str) -> bool:
    return os.environ.get(name, "").strip().lower() in TRUE_ENV_VALUES


def internal_agent_env(env: Mapping[str, str] | None = None) -> dict[str, str]:
    """Return ``env`` (default: this process's) for ucode's own call to an agent CLI.

    Use it for version, login and catalog checks, not for the launch that hands the terminal over.
    """
    return {**(os.environ if env is None else env), UCODE_DISPATCH_ACTIVE_ENV: "1"}
