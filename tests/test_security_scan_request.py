"""Validate the default-branch scanner's PR request without executing PR code."""

from pathlib import Path

WORKFLOW = Path(__file__).parent.parent / ".github/workflows/security-scan.yml"
HEAD = "a" * 40
BASE = "b" * 40
RUN_ID = 123


def test_scan_concurrency_isolates_each_ci_request():
    workflow = WORKFLOW.read_text()
    concurrency = workflow.split("\nconcurrency:\n", 1)[1].split("\njobs:\n", 1)[0]
    assert "group: security-scan-${{ github.event.workflow_run.id }}" in concurrency
    assert "cancel-in-progress: true" in concurrency


def test_scan_orchestration_and_policy_use_the_default_branch():
    workflow = WORKFLOW.read_text()
    trigger = workflow.split("\non:", 1)[1].split("\npermissions:\n", 1)[0]
    resolve, scan = workflow.split("\n  resolve:\n", 1)[1].split("\n  scan:\n", 1)
    assert "workflow_run:" in trigger and "types: [requested]" in trigger
    assert "pull_request:" not in trigger and "workflow_call:" not in trigger
    assert "workflows: [CI]" in trigger
    assert "uses:" not in resolve and "git " not in resolve
    assert "pull-requests: read" in resolve
    assert "actions: read" in resolve
    assert "runs-on: ubuntu-latest" in scan and "needs: resolve" in scan
    assert "POLICY_SHA: ${{ github.workflow_sha }}" in scan
    assert 'git fetch -q --depth=1 origin "$POLICY_SHA"' in scan
    assert 'git -C pr checkout -q --detach "$HEAD_SHA"' in scan
    assert "bootstrap" not in workflow and "${{ secrets." not in workflow
