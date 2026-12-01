- date: 2026-11-30
- test: Claude mod 2.1.325 setup budget
- kind: test bug
- PR: #1809

Job 142186176602 passed 29 native tests but setup took 32 s against its 25 s budget; the added apt setup was serialized with npm and uv. Independent installs now run concurrently and all child exit statuses remain required.
