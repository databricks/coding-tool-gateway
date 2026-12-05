"""Desktop credential command output, argument isolation, and failure behavior."""

import pytest
from typer.testing import CliRunner

from ucode.cli import app


@pytest.fixture
def runner():
    return CliRunner()


def test_desktop_auth_is_hidden_from_public_help(runner):
    result = runner.invoke(app, ["--help"])
    assert result.exit_code == 0
    assert "claude-desktop-auth" not in result.stdout
