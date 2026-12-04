"""Claude's launch-specific usage directory resolves the native session filename."""

import json
from decimal import Decimal

from typer.testing import CliRunner

from ucode.cli import app
from ucode.smart_routing import pricing


def test_usage_directory_resolves_encoded_session_and_spaced_paths(tmp_path):
    directory = tmp_path / "usage data"
    directory.mkdir()
    (directory / "session%2F%C3%A9.json").write_text(
        json.dumps(
            {
                "version": 2,
                "session_id": "session/é",
                "entries": [
                    {
                        "agent": "child",
                        "routed": True,
                        "served": "cheap",
                        "baseline": "expensive",
                        "usage": {"input_tokens": 1_000_000},
                    }
                ],
            }
        )
    )
    cache = tmp_path / "prices data.json"
    pricing.write_price_cache(
        cache,
        {
            "cheap": pricing.ModelPrice(input=Decimal("1")),
            "expensive": pricing.ModelPrice(input=Decimal("5")),
        },
    )
    result = CliRunner().invoke(
        app,
        [
            "smart-router-usage",
            "--harness",
            "claude",
            "--session",
            "session/é",
            "--usage-dir",
            str(directory),
            "--price-cache",
            str(cache),
        ],
    )
    assert result.exit_code == 0, result.output
    assert "$4.00 (80%)" in result.output
