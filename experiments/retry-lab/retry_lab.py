"""Measure one logical operation at the HTTP boundary. Python 3.11+."""

import argparse
import itertools
import json
import os
import platform
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from importlib.metadata import version
from pathlib import Path
from threading import Thread

# Last status repeats. These are synthetic scripts, independent of elapsed time.
CASES = {
    "healthy": [200],
    "invalid": [400],
    "outage": [503],
    "throttled": [429, 200],
    "late": [429, 429, 429, 200],
}
CLIENTS = ("openai", "anthropic", "bedrock")
POLICIES = ("sdk", "stacked", "app", "bounded")
MODEL = "local-fixture"
MESSAGE = [{"role": "user", "content": "ping"}]


def payload(api, status):
    if status == 200:
        if api == "bedrock":
            return {
                "output": {"message": {"role": "assistant", "content": [{"text": "ok"}]}},
                "stopReason": "end_turn",
                "usage": {"inputTokens": 1, "outputTokens": 1, "totalTokens": 2},
                "metrics": {"latencyMs": 1},
            }
        if api == "anthropic":
            return {
                "type": "message",
                "role": "assistant",
                "id": "msg_local",
                "model": MODEL,
                "content": [{"type": "text", "text": "ok"}],
                "stop_reason": "end_turn",
                "stop_sequence": None,
                "usage": {"input_tokens": 1, "output_tokens": 1},
            }
        return {
            "id": "chatcmpl-local",
            "object": "chat.completion",
            "created": 1,
            "model": MODEL,
            "choices": [
                {
                    "index": 0,
                    "finish_reason": "stop",
                    "message": {"role": "assistant", "content": "ok"},
                }
            ],
        }
    if api == "bedrock":
        return {
            "message": "fixture",
            "__type": {
                400: "ValidationException",
                429: "ThrottlingException",
                503: "ServiceUnavailableException",
            }[status],
        }
    kind = {400: "invalid_request_error", 429: "rate_limit_error", 503: "api_error"}[status]
    error = {"type": kind, "message": "fixture"}
    if api == "anthropic":
        return {"type": "error", "error": error}
    return {"error": dict(error, code="rate_limit_exceeded" if status == 429 else kind)}


@contextmanager
def fixture(api, script):
    """One isolated, serial request sequence. No request content is recorded."""
    if api not in CLIENTS or not script or set(script) - {200, 400, 429, 503}:
        raise ValueError("unsupported API or status script")
    events = []
    expected = {
        "openai": "/v1/chat/completions",
        "anthropic": "/v1/messages",
        "bedrock": "/model/local-fixture/converse",
    }[api]

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_POST(self):
            if self.path != expected:
                self.send_error(404)
                return
            self.rfile.read(int(self.headers.get("Content-Length", "0")))
            now = time.monotonic()
            status = script[min(len(events), len(script) - 1)]
            events.append(
                {
                    "ms": round(1000 * (now - server.started), 2),
                    "status": status,
                    "app_attempt": server.attempt,
                    "retry_after_ms": 1000 if status == 429 else None,
                }
            )
            body = payload(api, status)
            data = json.dumps(body).encode()
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            if status == 429:
                self.send_header("Retry-After", "1")
                if api == "bedrock":
                    self.send_header("x-amz-retry-after", "1000")
            if "__type" in body:
                self.send_header("x-amzn-errortype", body["__type"])
            self.end_headers()
            self.wfile.write(data)

    with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
        server.started, server.attempt = time.monotonic(), 1
        thread = Thread(target=server.serve_forever, args=(0.02,), daemon=True)
        thread.start()
        try:
            yield f"http://127.0.0.1:{server.server_port}", events, server
        finally:
            server.shutdown()
            thread.join()


def client(api, url, sdk_retries):
    if api == "openai":
        import httpx2
        import openai

        c = openai.OpenAI(
            http_client=httpx2.Client(trust_env=False),
            api_key="local",
            base_url=url + "/v1",
            timeout=5,
            max_retries=sdk_retries,
        )

        def call():
            result = c.chat.completions.create(model=MODEL, messages=MESSAGE)
            return result.choices[0].message.content

        return c, call, openai.APIStatusError, lambda exc: exc.status_code
    if api == "anthropic":
        import anthropic
        import httpx2

        c = anthropic.Anthropic(
            http_client=httpx2.Client(trust_env=False),
            api_key="local",
            base_url=url,
            timeout=5,
            max_retries=sdk_retries,
        )

        def call():
            result = c.messages.create(model=MODEL, messages=MESSAGE, max_tokens=5)
            return result.content[0].text

        return c, call, anthropic.APIStatusError, lambda exc: exc.status_code
    import boto3
    from botocore import UNSIGNED
    from botocore.config import Config
    from botocore.exceptions import ClientError

    cfg = Config(
        signature_version=UNSIGNED,
        proxies={},
        read_timeout=5,
        connect_timeout=5,
        retries={"mode": "standard", "total_max_attempts": 1 + sdk_retries},
    )
    c = boto3.session.Session().client(
        "bedrock-runtime",
        endpoint_url=url,
        region_name="us-east-1",
        aws_access_key_id="local",
        aws_secret_access_key="local",
        config=cfg,
    )

    def call():
        result = c.converse(
            modelId=MODEL, messages=[{"role": "user", "content": [{"text": "ping"}]}]
        )
        return result["output"]["message"]["content"][0]["text"]

    return c, call, ClientError, lambda exc: exc.response["ResponseMetadata"]["HTTPStatusCode"]


def early_gaps(events):
    """Arrival times approximate spacing. Allow 30 ms of scheduling tolerance."""
    return [
        i
        for i, (a, b) in enumerate(itertools.pairwise(events), 1)
        if a["retry_after_ms"] and b["ms"] - a["ms"] < a["retry_after_ms"] - 30
    ]


def probe(api, policy, case):
    outer = {"sdk": 1, "stacked": 3, "app": 3, "bounded": 4}[policy]
    inner = 2 if policy in ("sdk", "stacked") else 0
    with fixture(api, CASES[case]) as (url, events, server):
        c, call, http_error, code = client(api, url, inner)
        try:
            server.started = time.monotonic()
            for attempt in range(1, outer + 1):
                server.attempt = attempt
                try:
                    if call() != "ok":
                        raise RuntimeError("unexpected response")
                    status = 200
                    break
                except http_error as exc:
                    status = code(exc)
                    if status not in (429, 503) or attempt == outer:
                        break
                    if policy == "bounded":
                        # A case-specific policy for these fixtures, for comparison only.
                        if status == 503 and attempt >= 3:
                            break
                        headers = (
                            exc.response["ResponseMetadata"]["HTTPHeaders"]
                            if api == "bedrock"
                            else exc.response.headers
                        )
                        hint = float(headers.get("retry-after", "0"))
                        time.sleep(max(hint, 0.2 * 2 ** (attempt - 1)))
                    else:
                        # Intentionally naive example. It ignores the server hint.
                        time.sleep(0.2)
            elapsed = round((time.monotonic() - server.started) * 1000, 2)
        finally:
            c.close()
    if not events or events[-1]["status"] != status:
        raise RuntimeError("client outcome did not match the fixture")
    return {
        "api": api,
        "policy": policy,
        "case": case,
        "requests": len(events),
        "final_status": status,
        "elapsed_ms": elapsed,
        "early_after": early_gaps(events),
        "events": events,
    }


def violations(row, budget, enforce_wait):
    problems = []
    if budget is not None and row["requests"] > budget:
        problems.append("request budget")
    if enforce_wait and row["early_after"]:
        problems.append("early retry")
    if row["case"] in ("healthy", "throttled") and row["final_status"] != 200:
        problems.append("failed recovery")
    if row["case"] == "invalid" and row["requests"] != 1:
        problems.append("retried 400")
    if row["case"] == "late" and row["policy"] == "bounded" and row["final_status"] != 200:
        problems.append("failed late recovery")
    return problems


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--api", nargs="+", choices=CLIENTS, default=CLIENTS)
    parser.add_argument("--policy", nargs="+", choices=POLICIES, default=POLICIES)
    parser.add_argument("--case", nargs="+", choices=CASES, default=list(CASES))
    parser.add_argument(
        "--budget", type=int, help="fail above this many HTTP requests per operation"
    )
    parser.add_argument("--enforce-wait", action="store_true", help="flag short gaps after 429")
    parser.add_argument("--json", type=Path, help="write full timelines")
    args = parser.parse_args()
    # Keep local requests out of environment-configured proxies and tracing exporters.
    os.environ.update(
        NO_PROXY="localhost,127.0.0.1",
        no_proxy="localhost,127.0.0.1",
        AWS_EC2_METADATA_DISABLED="true",
        OTEL_SDK_DISABLED="true",
    )
    packages = [p for p in args.api if p != "bedrock"]
    if "bedrock" in args.api:
        packages.extend(["boto3", "botocore"])
    if "openai" in packages or "anthropic" in packages:
        packages.append("httpx2")
    versions = {p: version(p) for p in packages}
    print("Python", platform.python_version(), versions)
    jobs = [(a, p, k) for a in args.api for p in args.policy for k in args.case]
    with ThreadPoolExecutor(max_workers=6) as pool:
        rows = list(pool.map(lambda job: probe(*job), jobs))
    print("API        Policy   Case        HTTP   Final   Early   Time (ms)  Checks")
    for row in rows:
        row["violations"] = violations(row, args.budget, args.enforce_wait)
        print(
            f"{row['api']:10} {row['policy']:8} {row['case']:11} {row['requests']:4}   "
            f"{row['final_status']:5}   {len(row['early_after']):5}   {row['elapsed_ms']:9.0f}  "
            + (", ".join(row["violations"]) or "-")
        )
    if args.json:
        args.json.write_text(
            json.dumps(
                {
                    "python": platform.python_version(),
                    "packages": versions,
                    "budget": args.budget,
                    "enforce_wait": args.enforce_wait,
                    "runs": rows,
                },
                indent=2,
            )
            + "\n"
        )
    return int(any(row["violations"] for row in rows))


if __name__ == "__main__":
    sys.exit(main())
