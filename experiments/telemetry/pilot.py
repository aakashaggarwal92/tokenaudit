"""Local comparison of response hooks, retry history, HTTP sends, arrivals and commits."""
import argparse
from http.server import BaseHTTPRequestHandler, HTTPServer
import json
from pathlib import Path
import platform
import sqlite3
import sys
from tempfile import TemporaryDirectory
from threading import Thread
from time import monotonic_ns, sleep

import requests
from requests.adapters import HTTPAdapter
import urllib3
from urllib3.util.retry import Retry

# Each trial uses a fresh HTTP server and a separate SQLite database.
# Expected (application calls, received requests, committed writes).
EXPECTED = {
    "healthy": (1, 1, 0),
    "bad_input": (1, 1, 0),
    "outage": (3, 9, 0),
    "rate_fixed": (2, 4, 0),
    "rate_wait": (2, 4, 0),
    "drop_before": (1, 2, 1),
    "drop_after": (1, 2, 2),
    "drop_after_keyed": (1, 2, 1),
}


def run(case, path):
    start = monotonic_ns()
    def ms():
        return round((monotonic_ns() - start) / 1e6, 3)

    with sqlite3.connect(path) as db:
        db.execute("CREATE TABLE effects (id INTEGER PRIMARY KEY, op TEXT, dedup TEXT UNIQUE)")
    db.close()
    arrivals, responses, calls, sends = [], [], [], []
    writing = case.startswith("drop_")

    class Local(BaseHTTPRequestHandler):
        def log_message(self, *_):
            pass

        def do_POST(self):
            self.rfile.read(int(self.headers["Content-Length"]))
            event = {"received_ms": ms(), "call": int(self.headers["X-Call"])}
            arrivals.append(event)
            first_drop = writing and len(arrivals) == 1
            status = 200
            if case == "bad_input":
                status = 400
            elif case == "outage":
                status = 503
            elif case.startswith("rate_") and len(arrivals) <= 3:
                status = 429
            if writing and not (first_drop and case == "drop_before"):
                # SQLite allows multiple NULLs. Keyed repeats are ignored atomically.
                with sqlite3.connect(path) as db:
                    db.execute("INSERT INTO effects(op, dedup) VALUES(?,?) ON CONFLICT(dedup) DO NOTHING",
                               (self.headers["X-Operation"], self.headers.get("Idempotency-Key")))
                db.close()
            if first_drop:
                event["reply"] = "disconnect"
                self.close_connection = True
                return
            event["reply"] = status
            self.send_response(status)
            if status == 429:
                event["retry_after_ms"] = 1000
                self.send_header("Retry-After", "1")
            self.send_header("Content-Length", "2")
            event["reply_start_ms"] = ms()
            self.end_headers()
            self.wfile.write(b"{}")

    def on_response(r, **kwargs):
        responses.append({"call": int(r.request.headers["X-Call"]), "status": r.status_code,
                          "response_ms": ms(), "retry_history": [
                              h.status if h.status is not None else type(h.error).__name__
                              for h in r.raw.retries.history]})

    # The audit hook records the start of each header send, not packet delivery.
    # Trials are serial in this process, with a loopback client and no proxy.
    global active
    with HTTPServer(("127.0.0.1", 0), Local) as server, requests.Session() as session:
        server_thread = Thread(target=server.serve_forever, args=(0.01,), daemon=True)
        server_thread.start()
        session.trust_env = False
        session.hooks["response"].append(on_response)
        # Retrying POSTs deliberately models a risky policy inside this synthetic sandbox.
        retry = Retry(total=2, allowed_methods={"POST"}, status_forcelist=(429, 503),
                      respect_retry_after_header=True, raise_on_status=False, backoff_factor=0)
        session.mount("http://", HTTPAdapter(max_retries=retry))
        url = f"http://127.0.0.1:{server.server_port}/operation"
        try:
            for n in range(1, 4):
                headers = {"X-Call": str(n), "X-Operation": "one"}
                if case == "drop_after_keyed":
                    headers["Idempotency-Key"] = "stable-one"
                calls.append({"call": n, "start_ms": ms()})
                active = lambda: sends.append({"call": n, "send_ms": ms()})
                try:
                    response = session.post(url, headers=headers, data=b"{}", timeout=3,
                                            allow_redirects=False)
                finally:
                    active = None
                if response.status_code not in (429, 503) or n == 3:
                    break
                sleep(float(response.headers["Retry-After"]) if case == "rate_wait" else 0.2)
        finally:
            server.shutdown()
            server_thread.join()
    with sqlite3.connect(path) as db:
        rows = db.execute("SELECT id, op, dedup FROM effects ORDER BY id").fetchall()
    db.close()
    history_count = sum(1 + len(r["retry_history"]) for r in responses)
    gaps = [round(b["received_ms"] - a["reply_start_ms"], 3)
            for a, b in zip(arrivals, arrivals[1:]) if a["reply"] == 429]
    return dict(case=case, expected_writes=int(writing), app_calls=len(calls), response_hooks=len(responses),
                reconstructed_attempts=history_count, header_sends=len(sends),
                arrivals=len(arrivals), ledger_writes=len(rows), final_status=responses[-1]["status"],
                wait_gaps_ms=gaps, early_gaps=sum(g < 970 for g in gaps),
                evidence=dict(calls=calls, responses=responses, sends=sends,
                              server=arrivals, ledger=rows))


active = None
def audit(event, args):
    if event == "http.client.send" and active is not None and bytes(args[1]).startswith(b"POST "):
        active()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repeats", type=int, default=3)
    parser.add_argument("--cases", nargs="+", choices=list(EXPECTED), default=list(EXPECTED))
    parser.add_argument("--output", type=Path, default=Path("run.json"))
    args = parser.parse_args()
    if args.repeats < 1:
        parser.error("repeats must be positive")
    if args.output.resolve() == Path(__file__).with_name("observations.json").resolve():
        parser.error("Choose a new output path to preserve the published observations")
    sys.addaudithook(audit)
    trials = []
    with TemporaryDirectory() as tmp:
        for i in range(args.repeats):
            for name in dict.fromkeys(args.cases):
                r = run(name, Path(tmp) / f"{name}-{i}.db")
                trials.append(dict(trial=i+1, **r))
                print(i+1, name, r["app_calls"], r["header_sends"], r["arrivals"],
                      r["ledger_writes"], r["wait_gaps_ms"], flush=True)
    args.output.write_text(json.dumps(dict(python=platform.python_version(),
        requests=requests.__version__, urllib3=urllib3.__version__, trials=trials), indent=2)+"\n")
    for r in trials:
        name = r["case"]
        if (r["app_calls"], r["arrivals"], r["ledger_writes"]) != EXPECTED[name]:
            raise RuntimeError(f"Unexpected trial outcome in {name}, inspect {args.output}")
        if not (r["response_hooks"] == r["app_calls"] and r["reconstructed_attempts"] ==
                r["header_sends"] == r["arrivals"]):
            raise RuntimeError(f"Measurement difference in {name}, inspect {args.output}")
        if r["early_gaps"] != int(name == "rate_fixed"):
            raise RuntimeError(f"Unexpected wait in {name}, inspect {args.output}")
        if r["final_status"] != {"outage":503, "bad_input":400}.get(name, 200):
            raise RuntimeError(f"Unexpected status in {name}, inspect {args.output}")


if __name__ == "__main__":
    main()
