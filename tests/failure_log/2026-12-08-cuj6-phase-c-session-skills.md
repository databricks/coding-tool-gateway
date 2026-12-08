- date: 2026-12-08
- test: `tests/e2e_cuj/test_cuj6_repeated_config.py::TestCujRepeatedConfig::test_phase_c_managed_skill_stays_removed`
- kind: change detector
- PR: #2216

Every interactive Claude launch now prepares session routing, so it installs the
`smart-router` and `smart-router-orchestrator` session skills into `.claude/skills`, and
terminal `ug configure` leaves them in place. The test asserted that `.claude/skills` held
only the user's skill after phase C, so it failed on the session skills. It was removed;
`test_phase_b_managed_skill_stays_removed_across_launches` still covers managed-skill removal.
