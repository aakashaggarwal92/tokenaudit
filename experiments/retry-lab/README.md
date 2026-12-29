# Retry Lab

**How many HTTP requests does one failed AI call produce?**

Run real Python SDKs against a scripted loopback endpoint. Compare policies, inspect the wire attempts and enforce a request budget in CI. Open **report.html** directly to explore the included sample. Select a case and expand a policy to see the timestamps. Load another run with **Open run JSON**.

## Quick start

Use a clean Python 3.12 virtual environment. Internet access is needed to install dependencies. The included tests use synthetic input and dummy credentials. No live model account is needed.

```sh
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
python retry_lab.py --api openai --case outage --policy sdk stacked
python retry_lab.py --json run.json
python -m unittest -v
```

The **stacked** example calls the SDK up to three times. The SDK may make three attempts per invocation. A persistent 503 generated nine POSTs in each of the three pinned clients. The bundled Tenacity test independently reproduces this with OpenAI Chat Completions.

| Policy | SDK attempts per call | Application calls | Wait between application calls |
| --- | ---: | ---: | --- |
| sdk | 3 | 1 | None |
| stacked | 3 | 3 | Fixed 200 ms |
| app | 1 | 3 | Fixed 200 ms |
| bounded | 1 | 3 for 503, 4 for 429 | Larger of numeric Retry-After and 200 ms exponential backoff |

These settings are explicit. They do not describe every SDK's defaults. The last policy illustrates a tradeoff for these specific scripts. Production code also needs deadlines, jitter, retry classification and safeguards for side effects.

## Reproduce the tradeoff

Run `python retry_lab.py --case late`. The fixture sends three 429s with a one-second wait hint, then a 200 on request four. The SDK-only example stops after three tries. The stacked example succeeds, but the application immediately starts a new retry cycle after just 200 ms. The bounded example waits and recovers on request four. The response sequence follows the request count, so a 200 alone does not establish that the client waited long enough.

| Script | HTTP responses | What to examine |
| --- | --- | --- |
| healthy | 200 | One successful POST |
| invalid | 400 | No retries |
| outage | 503 repeatedly | Total requests before failure |
| throttled | 429, 200 | Recovery and first wait |
| late | 429, 429, 429, 200 | Whether the outer layer loses the wait hint |

## CI and integration

```sh
# Expected success
python retry_lab.py --policy bounded --budget 4 --enforce-wait --json report.json

# Expected exit code 1 when the observed count exceeds three
python retry_lab.py --api openai --policy stacked --case outage --budget 3
```

The budget is an assertion after each run. The fixture does not cut off requests. Early gaps are shown in every report. Use `--enforce-wait` to fail on them. The repository CI workflow checks the bounded example.

**Test your own application.** Adapt `ask_once` in test_retries.py to call your wrapper. Inject the local base URL, dummy credentials and a synthetic prompt. Keep the test isolated from live services, disable fallbacks to external endpoints, and use a dedicated test environment. The CLI exercises the four included policies only.

```python
from retry_lab import fixture
from test_retries import ask_once

with fixture("openai", [503, 200]) as (url, events, _):
    assert ask_once(url, sdk_retries=0) == "ok"
    assert len(events) <= 3
```

## Measurement boundaries

- Each row runs one synchronous operation in an isolated fixture. Rows can run concurrently. Tested routes are OpenAI Chat Completions, Anthropic Messages and Bedrock Converse with Boto3 standard retry mode.
- A 429 includes Retry-After of one second. Bedrock also gets x-amz-retry-after of 1000 ms. The fixture repeats its last response indefinitely. HTTP 503 has no delay hint.
- Time starts immediately before the application call. The server records request arrival offsets after reading each body. A gap under 970 ms following a one-second hint is flagged. Jitter and scheduling affect times. The sample is a single run and makes no latency ranking.
- Observed requests measure traffic. They cannot establish token consumption, billing, real provider availability or duplicate writes. Streams, network failures, gateways and tool side effects are outside this version.
- The local server records timing, status, wait hint and application-attempt number. It does not log bodies or authorization headers. Use only one serial operation per fixture. Custom wrappers must enforce their own network boundaries.
