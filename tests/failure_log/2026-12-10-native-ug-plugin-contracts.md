- date: 2026-12-10
- test: `tests/test_skills.py`, `tests/test_claude_mod.py`, `tests/test_claude_smart_routing_v2.py`
- kind: change detector
- PR: #2267

The namespace now comes from a native ug plugin. Contracts that expected generated
command files, renamed frontmatter, or the old alias directory now check the
native plugin manifest, unchanged skill resources, launch arguments and safe
removal of legacy generated aliases. Standalone skill compatibility remains covered.
