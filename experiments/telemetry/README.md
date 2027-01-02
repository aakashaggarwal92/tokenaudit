# Can a client tell whether a write happened twice?

In a local test, the same client status sequence (a connection error followed by HTTP 200) produced one committed write in one scenario and two in another. Counting attempts accurately did not distinguish the two outcomes.

## Reproduce

Tested with CPython 3.13.5, Requests 2.32.3 and urllib3 2.3.0. The version pins match the recorded trial. Use an isolated environment. Installation needs package access. The experiment itself uses only loopback HTTP, synthetic data and temporary SQLite files.

```sh
python3 -m venv .venv
. .venv/bin/activate
python -m pip install -r requirements.txt
python pilot.py --repeats 3 --output run.json
```

Allow about 20 seconds. Each row printed contains the repetition number, case, application calls, HTTP header sends, server arrivals, ledger writes and measured gaps in milliseconds after a rate limit. A successful exit means the expected counts, timing classification and final statuses matched in every trial. Timing can vary on busy hosts. The program writes the JSON before checking those expectations.

## Observed trial results

Each row gives counts per trial. The counts matched on all three repetitions. A dash means the operation does not write to the ledger.

| Script | Response hooks | Attempts reconstructed from history | Server arrivals | Final status | Writes |
|---|---:|---:|---:|---:|---:|
| healthy | 1 | 1 | 1 | 200 | – |
| bad_input | 1 | 1 | 1 | 400 | – |
| outage | 3 | 9 | 9 | 503 | – |
| rate_fixed | 2 | 4 | 4 | 200 | – |
| rate_wait | 2 | 4 | 4 | 200 | – |
| drop_before | 1 | 2 | 2 | 200 | 1 |
| drop_after | 1 | 2 | 2 | 200 | 2 |
| drop_after_keyed | 1 | 2 | 2 | 200 | 1 |

The 24 trials yielded 36 application calls and 36 response hooks. Counting each final response plus its urllib3 retry history reconstructed 75 attempts. A CPython audit hook observed 75 header sends. The receiver logged 75 arrivals. These totals depend on the chosen case mix. A response hook observes completed calls by design.

## How the comparison works

Each operation has a fresh server, client session and database. The application makes at most three calls. The adapter allows two retries per call for the scripted faults, deliberately allowing retries of POST requests in this controlled fixture. Do not copy this policy into a live application.

- The Requests response hook captures status and urllib3 retry history. All cases produce a final response. The reconstruction is incomplete when failures exhaust all attempts without returning a response.
- The CPython audit hook counts POST header send events. These indicate attempted sends. They cannot establish delivery in general. The server separately timestamps requests after reading each body. No packet capture is needed.
- The rate cases return three 429s with a one-second wait, then 200. The server measures the gap from just before sending headers to receiving the next request. This approximates the wait on loopback, with 30 ms tolerance. The outer retry waits either 200 ms or the requested interval. Only the former produced an early gap in each repetition.
- The write cases drop the first connection before or after the SQLite transaction commits. The second attempt receives HTTP 200. A separate connection reads the final rows after the server stops. Only the keyed variant uses a stable key and enforces uniqueness. Each operation should produce one row.
- Compare the unkeyed cases using final status, error class, hook count and request counts. These features match even when the underlying effects differ. Raw timestamps differ. The case name, server observations and ledger must be withheld from any client-only prediction.

## Interpretation

These are designed counterexamples in a serial test, not a measurement of production frequencies, provider billing, an AI SDK or a telemetry vendor. No model, gateway or OpenTelemetry exporter ran. The fixture does not simulate asynchronous completion, partial streams, crashes during commit, concurrent workers or network delays. A new connection per attempt and a single process make the local timing and ordering unusually simple.

The next comparison should add real SDK and gateway spans to the very same trials. Preserve logical operation IDs across calls and separate individual attempt IDs by hop. Check status and order alongside counts. Compare results with sampling off first. Treat unavailable data as unknown. In particular, a receiver count cannot determine charged tokens.

The file [observations.json](observations.json) holds the original 24 trials, individual timestamps, response histories and final SQLite row snapshots. Re-running the default command leaves it intact.

## Check a run with TokenAudit

From the repository root, inspect the [live report](https://aakashaggarwal92.github.io/tokenaudit/telemetry.html) or run these commands. The analysis of saved evidence needs only Python 3.10 or later.

```sh
python -m tokenaudit telemetry experiments/telemetry/observations.json \
  --json report.json --html audit.html

# The intentional early retries and duplicate writes yield exit 1.
python -m tokenaudit telemetry experiments/telemetry/observations.json --strict

# With the runner dependencies installed, try only the guarded and control cases.
python experiments/telemetry/pilot.py --repeats 1 --output clean.json \
  --cases healthy bad_input outage rate_wait drop_before drop_after_keyed
python -m tokenaudit telemetry clean.json --strict
```

The runner validates that the planned failure scenarios actually occurred. The analyzer answers a separate question about the safety of the observed behavior. For example, reproducing a duplicate write passes the runner's reproduction check and fails the strict analysis. An expected HTTP 503 by itself does not fail that analysis.

## Evidence format

Each entry in `trials` identifies one serial operation by its unique pair of `case` (string) and `trial` (positive integer). Supply `expected_writes` as a nonnegative integer for new cases. For the original eight cases the analyzer also accepts the original pilot format, expecting one write in the three disconnect scenarios and zero in the others. Each operation has an isolated ledger. Filter to the operation of interest before exporting. Never include credentials, message bodies or real business identifiers.

The analyzer uses these arrays inside `evidence` and ignores precomputed counts on the trial. Each call ID is a positive integer unique within the operation. Provide events in execution order.

| Array | Fields used |
| --- | --- |
| `calls` | One entry with `call` per application invocation |
| `responses` | `call`, integer HTTP `status`, and `retry_history` with previous HTTP statuses or error class names. Use an empty array for a known first-attempt response. |
| `sends` | One `call` entry per header send |
| `server` | `call`, `received_ms`, `reply` (HTTP status or `"disconnect"`). For a 429 followed by another attempt, include `reply_start_ms` and `retry_after_ms` (defaults to 1000 for legacy data). Use a common monotonic clock. |
| `ledger` | One array of three values per committed row, with a unique positive row ID, operation label and optional deduplication key (null when absent) |

A missing evidence array is invalid. An empty ledger means a confirmed count of zero. When any call lacks a response or retry history, the overall reconstructed count stays unknown. Reports omit raw ledger rows. Treat case names and error labels as potentially sensitive.

`--strict` checks missing receiver evidence, missing histories, per-call differences between send, retry-history and arrival counts, short waits after 429 and mismatched write counts. It does not prove that two events with equal counts share the same payload, validate the semantics of each database row, or guarantee exactly-once delivery.
