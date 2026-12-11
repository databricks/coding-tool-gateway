- date: 2026-11-26
- test: Windows Cowork UI Automation exception
- kind: caught regression
- PR: #1830

Jobs 139596088043 and 139596088133 failed because the short exception name in a catch could not resolve on Windows. The earlier Linux test created that short name as a synthetic type. Catches now use the fully qualified type after loading the UI Automation assemblies; a static regression pins the name and exercises the stale-read path.
