"""Temporary CI probe; remove after verifying the time-budget rejection."""

import time


def test_ci_slow_budget_probe():
    time.sleep(180)
