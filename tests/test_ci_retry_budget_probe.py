"""Temporary CI probe; remove after verifying the retry budget in GitHub Actions."""


def test_ci_retry_budget_probe(request):
    assert request.node.execution_count == 2, "Intentional first-attempt failure for budget probe"
