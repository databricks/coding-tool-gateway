- date: 2026-12-08
- test: `tests/test_cowork_routing.py::test_profile_edit_revalidates_before_next_orchestration`, `tests/test_cowork_routing.py::test_label_edit_reuses_validation`
- kind: caught regression
- PR: #2235

Profile changes invalidated the verdict without revalidating prompt or compaction, leaving
orchestration disabled. Even label-only edits lost the cached verdict. Both context assertions
failed before the fix.

Routing-input changes now revalidate once before orchestration resumes. Display labels are excluded
from validation identity, and ordinary cache hits do not authenticate or request validation.
