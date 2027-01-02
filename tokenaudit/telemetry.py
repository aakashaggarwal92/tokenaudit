"""Compare observations of the same serial HTTP operation at independent boundaries."""

from collections import Counter
from math import isfinite


def _integer(value, minimum=0):
    if type(value) is not int or value < minimum:
        raise ValueError(f"Expected integer >= {minimum}")
    return value


def _time(value):
    if type(value) not in (int, float) or not isfinite(value) or value < 0:
        raise ValueError("Expected nonnegative finite milliseconds")
    return value


def _text(value):
    if not isinstance(value, str) or not value.strip():
        raise ValueError("Expected a nonempty label")
    return value


def _status(value):
    if _integer(value, 100) > 599:
        raise ValueError("Expected an HTTP status")
    return value


def _trial(row):
    name = _text(row["case"])
    trial = _integer(row["trial"], 1)
    evidence = row["evidence"]
    calls, responses, sends, server, ledger = (
        evidence[k] for k in ("calls", "responses", "sends", "server", "ledger")
    )
    if not all(isinstance(x, list) for x in (calls, responses, sends, server, ledger)):
        raise ValueError("Each evidence channel must be an array")
    if not calls:
        raise ValueError("No application calls")
    ids = [_integer(c["call"], 1) for c in calls]
    if len(set(ids)) != len(ids):
        raise ValueError("Duplicate call ID")
    for events in (responses, sends, server):
        if any(_integer(e["call"], 1) not in ids for e in events):
            raise ValueError("Unrecognized call ID")

    # Check each call separately. Opposing count errors must not cancel in a total.
    issues = []
    arrivals = Counter(e["call"] for e in server)
    if set(ids) != set(arrivals):
        issues.append("Missing receiver evidence for a call")
    if arrivals != Counter(s["call"] for s in sends):
        issues.append("Send and arrival counts differ by call")
    by_call = {}
    history = {}
    for r in responses:
        key = r["call"]
        if key in by_call:
            raise ValueError("Repeated response hook for one call")
        by_call[key] = _status(r["status"])
        if r.get("retry_history") is not None:
            if not isinstance(r["retry_history"], list):
                raise ValueError("Expected an array for retry_history")
            history[key] = [
                _text(x) if isinstance(x, str) else _status(x) for x in r["retry_history"]
            ] + [by_call[key]]
    if len(history) != len(ids):
        issues.append("Incomplete client history")
    if any(len(seq) != arrivals[k] for k, seq in history.items()):
        issues.append("History and arrival counts differ by call")

    gaps = []
    replies = []
    previous = None
    for event in server:
        received = _time(event["received_ms"])
        if previous is not None:
            if received < previous["received_ms"]:
                raise ValueError("Receiver events out of order")
            if previous["reply"] == 429:
                start = _time(previous["reply_start_ms"])
                if not previous["received_ms"] <= start <= received:
                    raise ValueError("Invalid server reply timestamp")
                # The original pilot sent a fixed one-second Retry-After on every 429.
                wait = _time(previous.get("retry_after_ms", 1000))
                gap = round(received - start, 3)
                gaps.append({"gap_ms": gap, "wait_ms": wait, "early": gap < wait - 30})
        reply = event["reply"]
        replies.append(reply if reply == "disconnect" else _status(reply))
        previous = event
    if any(g["early"] for g in gaps):
        issues.append("Retried before the requested wait")

    # Accept the original 24 pilot trials. Other cases must specify a contract.
    defaults = dict.fromkeys(("healthy", "bad_input", "outage", "rate_fixed", "rate_wait"), 0)
    defaults.update(dict.fromkeys(("drop_before", "drop_after", "drop_after_keyed"), 1))
    expected = _integer(row.get("expected_writes", defaults.get(name)))
    if any(not isinstance(record, list) or len(record) != 3 for record in ledger):
        raise ValueError("Expected ledger rows [row ID, operation, key]")
    if len({_integer(r[0], 1) for r in ledger}) != len(ledger):
        raise ValueError("Repeated ledger row ID")
    if len(ledger) != expected:
        issues.append("Extra writes" if len(ledger) > expected else "Missing writes")
    return {
        "case": name, "trial": trial, "calls": len(ids), "hooks": len(responses),
        "history": sum(map(len, history.values())) if len(history) == len(ids) else None,
        "sends": len(sends), "arrivals": len(server), "writes": len(ledger),
        "expected_writes": expected, "status": by_call.get(ids[-1]),
        "client": [history.get(k) for k in ids], "replies": replies,
        "gaps": gaps, "issues": issues,
    }


def analyze_telemetry(data):
    """Recompute counts from evidence. Never infer a token charge from a request."""
    if not isinstance(data, dict) or not isinstance(data.get("trials"), list) or not data["trials"]:
        raise ValueError("Expected a nonempty trials array")
    try:
        rows = [_trial(row) for row in data["trials"]]
    except (KeyError, AttributeError, TypeError, OverflowError) as exc:
        raise ValueError(f"Malformed telemetry evidence ({exc})") from exc
    if len({(r["case"], r["trial"]) for r in rows}) != len(rows):
        raise ValueError("Repeated case and trial")
    totals = {k: sum(r[k] for r in rows) for k in ("calls", "hooks", "sends", "arrivals", "writes")}
    totals["history"] = (sum(r["history"] for r in rows)
                         if all(r["history"] is not None for r in rows) else None)
    totals["early"] = sum(g["early"] for r in rows for g in r["gaps"])
    totals["wrong_writes"] = sum(r["writes"] != r["expected_writes"] for r in rows)
    totals["flagged"] = sum(bool(r["issues"]) for r in rows)
    return {"totals": totals, "trials": rows}
