# Contributing

Good first contributions include a synthetic workflow, a small anonymized trace fixture, or a regression test for a pricing edge case.

1. Fork the repository and use a feature branch. Use Python 3.10 or later.
2. Add a focused test. Keep the core free of runtime dependencies and live API calls.
3. Run `python -m unittest discover -s tests -v`. If the demo or template changes, regenerate `demo/index.html` with `python -m tokenaudit demo --html demo/index.html` before testing.
4. For optional experiments, use separate virtual environments. Regenerate both demo pages with the commands in the [development guide](README.md#development). Keep the recorded pilot unchanged when testing new runs.
5. Explain the behavior change and include the command to reproduce it. Share synthetic data only.

A new scenario should define its initial state, action, fault, expected final state and an independent pass condition. Document illustrative rates separately from measured usage. Contributions are under the repository's Apache 2.0 license.
