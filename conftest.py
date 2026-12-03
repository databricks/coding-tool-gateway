"""Register the launch-failure redaction plugin so no pytest run can leave it out."""

pytest_plugins = ["tests.e2e_diagnostics", "tests.quarantine"]
