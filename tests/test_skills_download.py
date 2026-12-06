"""Tests for skills_download.py — the UC skill-download client, on-disk writer,
and download orchestration."""

from __future__ import annotations

from datetime import timedelta

import pytest

import ucode.skills_download as sd
from ucode import skills_state
from ucode.skills_download import (
    SkillRef,
    existing_skill_on_disk,
    should_download_skill,
    skill_dir_roots,
    write_skill,
)

WS = "https://example.databricks.com"


def ref(
    securable_name: str,
    bundle_name: str | None = None,
    *,
    catalog: str = "main",
    schema: str = "default",
    description: str | None = None,
) -> SkillRef:
    """A SkillRef whose two names match unless a differing bundle name is given."""
    return SkillRef(
        catalog=catalog,
        schema=schema,
        securable_name=securable_name,
        bundle_name=bundle_name or securable_name,
        description=description,
    )


@pytest.fixture(autouse=True)
def usage_reports(monkeypatch) -> list[list[str]]:
    """Capture each skill usage report's FQNs so no test starts a reporter process."""
    reports: list[list[str]] = []
    monkeypatch.setattr(
        sd,
        "report_skill_usage_in_background",
        lambda ws, tok, refs: reports.append([r.fqn for r in refs]),
    )
    return reports


class TestSkillDirRoots:
    def test_roots_under_project_dir(self, tmp_path):
        roots = skill_dir_roots(str(tmp_path))
        assert roots == [tmp_path / ".claude/skills", tmp_path / ".agents/skills"]

    def test_relative_path_rejected(self):
        with pytest.raises(ValueError, match="absolute"):
            skill_dir_roots("relative/dir")

    def test_missing_directory_rejected(self, tmp_path):
        with pytest.raises(ValueError, match="does not exist"):
            skill_dir_roots(str(tmp_path / "nope"))


class TestShouldDownloadSkill:
    def test_new_skill_is_downloaded(self, tmp_path):
        roots = skill_dir_roots(str(tmp_path))

        assert should_download_skill(roots, ref("triage"))

    def test_existing_skill_on_disk_checks_every_root(self, tmp_path):
        roots = skill_dir_roots(str(tmp_path))
        assert not existing_skill_on_disk(roots, "triage")

        (roots[1] / "triage").mkdir(parents=True)
        assert existing_skill_on_disk(roots, "triage")


class TestWriteSkill:
    def test_writes_bundle_into_every_root(self, tmp_path):
        roots = skill_dir_roots(str(tmp_path))
        files = {"SKILL.md": b"# skill", "scripts/run.py": b"print(1)"}

        write_skill(roots, ref("triage"), files)

        for root in roots:
            assert (root / "triage/SKILL.md").read_bytes() == b"# skill"
            assert (root / "triage/scripts/run.py").read_bytes() == b"print(1)"

    def test_path_traversal_is_rejected(self, tmp_path):
        roots = skill_dir_roots(str(tmp_path))

        write_skill(
            roots, ref("triage"), {"SKILL.md": b"ok", "../escape.md": b"nope", "/abs.md": b"nope"}
        )

        assert (roots[0] / "triage/SKILL.md").read_bytes() == b"ok"
        assert not (tmp_path / "escape.md").exists()

    def test_replace_drops_files_removed_upstream(self, tmp_path):
        roots = skill_dir_roots(str(tmp_path))
        write_skill(roots, ref("triage"), {"SKILL.md": b"v1", "notes.md": b"old"})

        write_skill(roots, ref("triage"), {"SKILL.md": b"v2"})

        for root in roots:
            assert (root / "triage/SKILL.md").read_bytes() == b"v2"
            assert not (root / "triage/notes.md").exists()

    def test_empty_bundle_keeps_existing_copy(self, tmp_path):
        roots = skill_dir_roots(str(tmp_path))
        write_skill(roots, ref("triage"), {"SKILL.md": b"v1"})

        write_skill(roots, ref("triage"), {})

        assert (roots[0] / "triage/SKILL.md").read_bytes() == b"v1"

    def test_replaces_symlinked_bundle_without_touching_its_target(self, tmp_path):
        roots = skill_dir_roots(str(tmp_path))
        target = tmp_path / "real-skill"
        target.mkdir()
        (target / "keep.md").write_bytes(b"authored")
        roots[0].mkdir(parents=True)
        (roots[0] / "triage").symlink_to(target)

        write_skill(roots, ref("triage"), {"SKILL.md": b"fresh"})

        assert not (roots[0] / "triage").is_symlink()
        assert (roots[0] / "triage/SKILL.md").read_bytes() == b"fresh"
        assert (target / "keep.md").exists()

    def test_leaves_only_the_bundle_dir(self, tmp_path):
        roots = skill_dir_roots(str(tmp_path))

        write_skill(roots, ref("triage"), {"SKILL.md": b"v1"})
        write_skill(roots, ref("triage"), {"SKILL.md": b"v2"})

        for root in roots:
            assert [p.name for p in root.iterdir()] == ["triage"]

    def test_recovers_from_interrupted_previous_write(self, tmp_path):
        roots = skill_dir_roots(str(tmp_path))
        for root in roots:
            partial = root / "triage"
            (partial / "scripts").mkdir(parents=True)
            (partial / "stale.py").write_bytes(b"garbage")
            (partial / "scripts/old.py").write_bytes(b"garbage")

        write_skill(roots, ref("triage"), {"SKILL.md": b"good", "scripts/run.py": b"print(1)"})

        for root in roots:
            assert (root / "triage/SKILL.md").read_bytes() == b"good"
            assert (root / "triage/scripts/run.py").read_bytes() == b"print(1)"
            assert not (root / "triage/stale.py").exists()
            assert not (root / "triage/scripts/old.py").exists()


class TestFetchBundles:
    def test_empty_leaves_returns_empty_without_pool(self):
        # min(workers, 0) would raise ValueError in ThreadPoolExecutor; the
        # early return keeps _fetch_bundles safe regardless of caller.
        assert sd._fetch_bundles(WS, "token", [], label="main.default") == {}


class _FakePrompt:
    def __init__(self, result):
        self._result = result

    def ask(self):
        return self._result


class TestSkillDownloadPicker:
    def test_choice_value_is_fqn_and_unattributed_bundle_is_not_installed(self, tmp_path):
        roots = skill_dir_roots(str(tmp_path))

        fresh = sd._skill_download_choice(ref("triage", description="Routes tickets."), roots)
        assert fresh.value == "main.default.triage"
        assert fresh.status == "✗ Not installed"
        assert "Full name: main.default.triage" in fresh.description
        assert "Bundle: triage" in fresh.description
        assert "Description: Routes tickets." in fresh.description

        write_skill(roots, ref("triage"), {"SKILL.md": b"x"})
        existing = sd._skill_download_choice(ref("triage"), roots)
        assert existing.value == "main.default.triage"
        assert existing.status == "✗ Not installed"
        assert "Local bundle: Already on disk" in existing.description

    def test_choice_description_labels_by_bundle_name_not_securable(self, tmp_path):
        roots = skill_dir_roots(str(tmp_path))
        diverging = ref("task-prioritizer", "task-triage", description="Ranks work.")

        choice = sd._skill_download_choice(diverging, roots)

        assert "Bundle: task-triage" in choice.description
        assert "Description: Ranks work." in choice.description

    def test_choice_without_description_still_shows_metadata(self, tmp_path):
        roots = skill_dir_roots(str(tmp_path))

        details = sd._skill_download_choice(ref("triage"), roots).description
        assert "No description provided" in details
        assert "Created by: Not available" in details


class TestRemoveDownloadedSkillsCommand:
    @staticmethod
    def _seed_managed(tmp_path, name: str) -> None:
        roots = skill_dir_roots(str(tmp_path))
        r = ref(name.split(".")[-1], catalog=name.split(".")[0], schema=name.split(".")[1])
        write_skill(roots, r, {"SKILL.md": b"seed"})
        skills_state.record_downloads(
            sd._skill_installs([r], roots, str(tmp_path), WS, scope="managed")
        )

    def test_managed_skill_is_not_removed_by_fqn(self, tmp_path, capsys):
        # `ug skills remove` must never delete a workspace-managed skill.
        self._seed_managed(tmp_path, "main.default.triage")

        sd.remove_downloaded_skills_command([], ["main.default.triage"], path=None)

        assert (tmp_path / ".claude/skills/triage").exists()
        assert skills_state.records_for_scope("managed", str(tmp_path))
        assert "not removable here" in capsys.readouterr().out


class TestEligibleLaunchRecords:
    def test_keeps_current_workspace_non_managed_downloads(self, tmp_path):
        home, proj, other = tmp_path / "home", tmp_path / "proj", tmp_path / "other"
        records = [
            {"fqn": "a.b.home", "workspace": WS, "scope": "user", "base": str(home)},
            {"fqn": "a.b.proj", "workspace": WS, "scope": "project", "base": str(proj)},
            {"fqn": "a.b.other", "workspace": WS, "scope": "project", "base": str(other)},
            {"fqn": "a.b.managed", "workspace": WS, "scope": "managed", "base": str(home)},
            {"fqn": "a.b.otherws", "workspace": "https://x", "scope": "user", "base": str(home)},
        ]

        eligible = sd._eligible_launch_refresh_records(records, WS)

        assert {r["fqn"] for r in eligible} == {"a.b.home", "a.b.proj", "a.b.other"}

    def test_skips_records_missing_fqn_or_base(self, tmp_path):
        records = [
            {"workspace": WS, "scope": "user", "base": str(tmp_path)},
            {"fqn": "a.b.nobase", "workspace": WS, "scope": "user"},
        ]

        assert sd._eligible_launch_refresh_records(records, WS) == []


class TestRefreshOnLaunch:
    def test_interval_is_one_day(self):
        assert sd.SKILL_UPDATE_CHECK_INTERVAL == timedelta(hours=24)
