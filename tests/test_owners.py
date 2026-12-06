"""Ownership validation must cover every collected case before selection."""

import os
import subprocess
import sys
from pathlib import Path

import pytest

from tests.owners import TestOwner


@pytest.mark.owner(test_owner=TestOwner.LILLY_LUO)
@pytest.mark.parametrize(
    ("source", "expected", "diagnostic"),
    [
        (
            "@pytest.mark.owner(test_owner=TestOwner.LILLY_LUO)\ndef test_owned(): pass\n",
            0,
            "1 passed",
        ),
        ("def test_missing(): pass\n", 4, "expected exactly one owner marker, got 0"),
        (
            "@pytest.mark.owner(test_owner='lilly-luo')\ndef test_string(): pass\n",
            4,
            "test_owner must be a TestOwner enum member",
        ),
        (
            "@pytest.mark.owner(test_owner=None)\ndef test_none(): pass\n",
            4,
            "test_owner must be a TestOwner enum member",
        ),
        (
            "@pytest.mark.owner(TestOwner.LILLY_LUO)\ndef test_positional(): pass\n",
            4,
            "use @pytest.mark.owner(test_owner=TestOwner.MEMBER)",
        ),
        (
            "@pytest.mark.owner()\ndef test_empty(): pass\n",
            4,
            "use @pytest.mark.owner(test_owner=TestOwner.MEMBER)",
        ),
        (
            "@pytest.mark.owner(test_owner=TestOwner.LILLY_LUO, extra=True)\n"
            "def test_extra(): pass\n",
            4,
            "use @pytest.mark.owner(test_owner=TestOwner.MEMBER)",
        ),
        (
            "@pytest.mark.owner(test_owner=TestOwner.LILLY_LUO)\n"
            "@pytest.mark.owner(test_owner=TestOwner.JTSIV1)\n"
            "def test_duplicate(): pass\n",
            4,
            "expected exactly one owner marker, got 2",
        ),
        (
            "class TestCases:\n"
            "    @pytest.mark.owner(test_owner=TestOwner.LILLY_LUO)\n"
            "    @pytest.mark.parametrize('value', [1, 2])\n"
            "    def test_parameter(self, value): assert value > 0\n",
            0,
            "2 passed",
        ),
        (
            "@pytest.mark.owner(test_owner=TestOwner.LILLY_LUO)\n"
            "class TestInherited:\n"
            "    def test_inherited(self): pass\n",
            0,
            "1 passed",
        ),
        (
            "@pytest.mark.owner(test_owner=TestOwner.LILLY_LUO)\n"
            "class TestDuplicate:\n"
            "    @pytest.mark.owner(test_owner=TestOwner.JTSIV1)\n"
            "    def test_duplicate(self): pass\n",
            4,
            "expected exactly one owner marker, got 2",
        ),
        (
            "@pytest.mark.skip(reason='ownership still required')\ndef test_skipped(): pass\n",
            4,
            "expected exactly one owner marker, got 0",
        ),
    ],
    ids=[
        "valid",
        "missing",
        "string",
        "none",
        "positional",
        "empty",
        "extra",
        "duplicate",
        "class-parameters",
        "class-inherited",
        "class-duplicate",
        "skipped",
    ],
)
def test_collection_ownership(tmp_path, source, expected, diagnostic):
    result = _run_collection_case(tmp_path, source, plugin=True)
    assert result.returncode == expected, result.stdout + result.stderr
    assert diagnostic in result.stdout + result.stderr


@pytest.mark.owner(test_owner=TestOwner.LILLY_LUO)
def test_unowned_case_is_validated_before_deselection(tmp_path):
    result = _run_collection_case(
        tmp_path, "def test_unselected(): pass\n", plugin=True, arguments=["-k", "never_matches"]
    )
    assert result.returncode == 4, result.stdout + result.stderr
    assert "test_unselected: expected exactly one owner marker, got 0" in result.stderr


@pytest.mark.owner(test_owner=TestOwner.LILLY_LUO)
def test_synthetic_cases_without_plugin_do_not_require_ownership(tmp_path):
    result = _run_collection_case(tmp_path, "def test_synthetic(): pass\n", plugin=False)
    assert result.returncode == 0, result.stdout + result.stderr
    assert "1 passed" in result.stdout


def _run_collection_case(tmp_path, source, *, plugin, arguments=()):
    (tmp_path / "test_case.py").write_text(
        "import pytest\nfrom tests.owners import TestOwner\n\n" + source,
        encoding="utf-8",
    )
    env = dict(os.environ)
    env.pop("PYTEST_ADDOPTS", None)
    root = str(Path(__file__).resolve().parents[1])
    env["PYTHONPATH"] = os.pathsep.join(filter(None, [root, env.get("PYTHONPATH")]))
    return subprocess.run(
        [
            sys.executable,
            "-m",
            "pytest",
            "-q",
            "-o",
            "addopts=",
            "--strict-markers",
            *(["-p", "tests.owners"] if plugin else []),
            *arguments,
        ],
        cwd=tmp_path,
        env=env,
        capture_output=True,
        text=True,
        timeout=30,
    )
