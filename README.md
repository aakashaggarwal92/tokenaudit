# TokenAudit

**What did a workflow cost, how many times did it run, and what did it actually change?**

TokenAudit is a local Python tool that prices AI workflow traces, compares two runs of the same tasks, and identifies exactly which outcomes got worse. The telemetry experiment compares retry history, HTTP sends, server arrivals and committed writes from the same operation.

[Telemetry demo](https://aakashaggarwal92.github.io/tokenaudit/telemetry.html) · [Workflow demo](https://aakashaggarwal92.github.io/tokenaudit/) · [Walkthrough](#demo) · [Quick start](#quick-start) · [Trace format](docs/trace-format.md) · [Research plan](docs/research.md) · [Retry Lab](experiments/retry-lab/README.md) · [Apache 2.0](LICENSE)

![TokenAudit demo comparing baseline, compact and hybrid refund policies by estimated USD and verified orders](docs/comparison.svg)

## Demo

### Did a successful retry write twice?

[Explore the telemetry report](https://aakashaggarwal92.github.io/tokenaudit/telemetry.html) and select **Write cases**. Both disconnects produce a client protocol error followed by HTTP 200. The ledger reveals which retry duplicated a write.

| First connection drops | Server arrivals | Final HTTP status | SQLite writes |
| --- | ---: | ---: | ---: |
| Before commit | 2 | 200 | 1 |
| After commit | 2 | 200 | **2** |
| After commit, with a stable key enforced by SQLite | 2 | 200 | 1 |

Across **24 local trials**, 36 response hooks captured completed calls. Adding urllib3 retry history reconstructed all 75 requests received by the server. The report flags three duplicate writes and three early retries. These are deliberately injected faults. No model provider, payment service or telemetry vendor was involved.

From a local checkout, run the analyzer without installing dependencies.

```sh
python -m tokenaudit telemetry experiments/telemetry/observations.json --html audit.html --json report.json
```

Add `--strict` to exit 1 when checks fail. The example intentionally fails that check. See the [experiment guide](experiments/telemetry/README.md) for a passing fixture, raw data format, reproduction commands and limitations. The telemetry command accepts the pilot evidence format. The cost audit below separately supports OTLP JSON.

### Can a cheaper agent handle refunds?

**[Open the interactive demo](https://aakashaggarwal92.github.io/tokenaudit/)** in your browser. No sign-in or API key required.

For offline use, [download the HTML file](https://github.com/aakashaggarwal92/tokenaudit/raw/refs/heads/main/demo/index.html) and open it locally. You can also [inspect the HTML](demo/index.html) or regenerate it with the command below.

1. Choose **Compact**, then filter to **Regressions**. Four orders appear.
2. Expand **ORD-003**. The refund succeeded, its acknowledgment was lost, and a blind retry issued a second refund.
3. Choose **Hybrid** and search for **003**. This run checks the ledger after the timeout and leaves one refund.
4. Compare the token and cost totals. The hybrid run uses more tokens than the baseline and still costs less at the supplied prices.

| Policy | Model calls | Tokens | Estimated USD | Correct ledgers | USD per correct task |
| --- | ---: | ---: | ---: | ---: | ---: |
| Baseline | 28 | 72,830 | $0.205510 | 12/12 | $0.017126 |
| Compact | 27 | 66,720 | $0.026880 | 8/12 | $0.003360 |
| Hybrid | 31 | 80,130 | $0.118845 | 12/12 | $0.009904 |

**What the numbers mean.** The demo executes deterministic rules on 12 synthetic orders with a fresh in-memory ledger per run. It simulates model calls, token counts and prices. No real provider or payment service is contacted. The 42.2% reduction for Hybrid demonstrates the calculation. Production savings require tests on your own workflows.

## Quick start

Python 3.10 or later. The core has zero runtime dependencies. Run these commands from the repository root.

```sh
git clone https://github.com/aakashaggarwal92/tokenaudit.git
cd tokenaudit
python -m tokenaudit demo --html audit.html --json report.json
```

Open `audit.html`. To use the shorter `tokenaudit` command from any directory, install the local package with `python -m pip install .` in a virtual environment.

### Audit an existing workflow

```sh
python -m tokenaudit audit examples/trace.json --prices examples/prices.json --html audit.html
```

Accepted inputs include one task per line in JSONL, a JSON array of tasks, or a supported OpenTelemetry OTLP JSON trace export. Prices are USD per million tokens. Replace the example rates before pricing your traffic. See the [field mapping and privacy notes](docs/trace-format.md).

### Compare two runs in CI

```sh
python -m tokenaudit compare examples/baseline.jsonl examples/hybrid.jsonl \
  --prices examples/prices.json --max-usd 0.12 --fail-on-regression \
  --html audit.html --json report.json
```

Replace `hybrid.jsonl` with `compact.jsonl` to exercise the failing check. A cheaper run can fail if even one previously successful task regresses. New successes are reported separately. Both files must have the same task IDs and complete outcome labels.

| Exit | Meaning |
| ---: | --- |
| 0 | Analysis finished and all enabled checks passed |
| 1 | A cost, regression or strict telemetry check failed. Reports are still written. |
| 2 | Invalid command, input data, price map or output path |

### Use the Python API

```python
from tokenaudit import audit, compare

prices = {"router": {"input": 2, "output": 8, "cached": 0.5}}
tasks = [{"id": "T1", "ok": True, "calls": [
    {"step": "route", "model": "router", "input": 500, "cached": 200, "output": 25}
]}]
baseline = audit(tasks, prices)
candidate = audit([{**tasks[0], "ok": False}], prices)
assert compare(baseline, candidate)["regressions"] == ["T1"]
```

## How it works

1. **Collect** one record per model call, including retries. Group calls by stable task ID.
2. **Price** uncached input, cached reads and total output separately. Reasoning is a subset of output.
3. **Verify** outcomes using a task-specific check, such as a database assertion. Supply the result in `ok`.
4. **Compare** actual runs. Inspect individual regressions, total cost and spend per correct task.

The CLI does not infer business success from an HTTP status, validate a provider's invoice, or predict what a different model would have done. Run the alternative workflow in an isolated environment before comparing it. Generated reports contain identifiers and call metadata. Keep customer data outside Git.

## Experiments and roadmap

- [Telemetry pilot](experiments/telemetry/README.md) compares client and server events with SQLite commits. [Raw observations](experiments/telemetry/observations.json) include every repeat.
- [Retry Lab](experiments/retry-lab/README.md) runs three real Python SDKs against local HTTP failures. Includes a separate interactive report and 60 recorded cases. Its request counts are independent of billing.
- [Experiment design](docs/research.md) explains the refund simulator, assumptions, limitations and a protocol for testing model substitutions.
- **Next** — compare emitted HTTP spans with receiver logs during the same SDK runs, including incomplete responses and delayed commits.
- **Research** — investigate whether an action-conditioned model can predict downstream regressions better than simple rules. Version 0.2 measures observed behavior. Failure prediction and production validation remain open research questions.

## Development

```sh
python -m unittest discover -s tests -v
python -m tokenaudit demo --html demo/index.html
python -m tokenaudit telemetry experiments/telemetry/observations.json --html demo/telemetry.html
```

The optional SDK experiment has its [own dependencies](experiments/retry-lab/requirements.txt). See [contributing](CONTRIBUTING.md) for how to add a case and [security](SECURITY.md) for reporting sensitive issues.

## License

[Apache License 2.0](LICENSE) · Copyright 2026 Aakash Aggarwal
