- date: 2026-11-30
- test: `test_startup_validation_gets_the_launch_model_list_and_provider`
- kind: change detector
- PR: #850

Startup validation now receives the launch file-publication lifetime. Accept that argument while retaining all workspace, token, model, router, path and provider assertions.
