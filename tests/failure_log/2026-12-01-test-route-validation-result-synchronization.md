- date: 2026-12-01
- test: `tests/test_route_validation.py` result synchronization
- kind: test bug
- PR: #1971

Jobs 142109401411 and 142266962826 exposed raw reads during replacement and a separate 3-second polling deadline shorter than the worker deadline; tests now join the publisher before inspecting its complete result.
