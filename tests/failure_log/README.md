# Test failure log

Every fixed test failure gets its own file in this directory, named
`YYYY-MM-DD-<test-slug>.md`. Add a new file for each fixed failure, edit an existing entry
only to update that same failure's status, and do not add an index or a list of entries:
separate files keep concurrent PRs from touching the same lines, so they do not conflict. List
entries with `ls tests/failure_log` and filter them with `grep -l "kind: change detector"`.

Each entry starts with these fields, then a blank line and what changed:

```markdown
- date: 2026-11-21
- test: `tests/test_example.py::test_name`
- kind: test bug
- PR: #1823

What failed, why, and what changed.
```

After two weeks of entries, a file whose failures were all change detectors is reviewed case
by case: a case is deleted only when the cases left in the file, or elsewhere, still cover the
behavior it was meant to check, and the pattern it followed is banned in `AGENTS.md`. Tests for
authorization, privacy, migrations or concurrency are never deleted, whatever their record.

- **caught regression**: the test failed because product behavior broke, and the fix was in `src/`.
- **change detector**: the test failed on a correct change because it pinned an implementation
  detail (exact wording, call order, private structure), and the fix was in the test.
- **test bug**: the test failed without any product change, from nondeterminism or a dependence on
  its environment, and the fix was in the test. These count toward neither deletion nor keeping.
- **pending investigation**, **third-party app defect**, **provider response / adapter defect**:
  the cause is open or outside this repository. These do not count toward test-retirement
  decisions; the body records the current status.

Collection started 2026-11-21.
