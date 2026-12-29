"""Small, deterministic refund sandbox. All token counts and prices are illustrative."""

from .core import audit, compare

PRICES = {
    "large-demo": {"input": 5, "cached": 1, "output": 15},
    "small-demo": {"input": 0.5, "cached": 0.1, "output": 1.5},
}

# Days since purchase, final sale, already refunded, simulated first write.
ORDERS = [
    (5, False, False, "ok"),
    (35, False, False, "ok"),
    (14, False, False, "lost_ack"),
    (2, True, False, "ok"),
    (21, False, False, "not_sent"),
    (29, False, False, "ok"),
    (7, False, True, "ok"),
    (31, False, False, "ok"),
    (30, False, False, "ok"),
    (8, False, False, "lost_ack"),
    (50, True, False, "ok"),
    (18, False, False, "ok"),
]


def run(policy):
    """Execute fresh tool state for each policy. There is no live inference or money movement."""
    if policy not in ("baseline", "compact", "hybrid"):
        raise ValueError("Unknown policy")
    rows = []
    for i, (days, final, paid, fault) in enumerate(ORDERS, 1):
        calls = []
        ledger = int(paid)
        expected = int(paid or (days <= 30 and not final))
        small = policy != "baseline"

        def invoke(step, compact=False, retry=False, *, calls=calls, i=i):
            calls.append(
                {
                    "step": step,
                    "model": "small-demo" if compact else "large-demo",
                    "input": 1900 + 40 * i + 350 * len(calls),
                    "cached": 800,
                    "output": 80 if compact else 260,
                    "reasoning": 20 if compact else 140,
                    "retry": retry,
                }
            )

        invoke("Check eligibility", small)
        # Compact rule checks only the date. The hybrid escalates flagged orders.
        if policy == "hybrid" and (final or paid):
            invoke("Review exception")
            small = False
        eligible = days <= 30 and (small or not (paid or final))
        if eligible:
            if fault != "not_sent":
                ledger += 1
            if fault != "ok":
                if policy == "compact":
                    invoke("Repeat after timeout", True, retry=True)
                    ledger += 1
                else:
                    invoke("Check ledger after timeout")
                    if not ledger:
                        invoke("Retry missing write", retry=True)
                        ledger += 1
        invoke("Compose response", compact=True)
        cause = {"lost_ack": "Acknowledgment lost", "not_sent": "Request dropped"}.get(
            fault,
            "Already refunded"
            if paid
            else "Final sale"
            if final
            else "Outside window"
            if days > 30
            else "Standard refund",
        )
        rows.append(
            {
                "id": f"ORD-{i:03d}",
                "ok": ledger == expected,
                "calls": calls,
                "note": f"{cause} · day {days} · ledger {ledger}, expected {expected}",
            }
        )
    return rows


def build_demo():
    raw = {name: run(name) for name in ("baseline", "compact", "hybrid")}
    runs = {name: audit(rows, PRICES) for name, rows in raw.items()}
    for name in runs:
        for row in raw[name]:
            runs[name]["tasks"][row["id"]]["note"] = row["note"]
    return {
        "demo": True,
        "runs": runs,
        "comparisons": {
            name: compare(runs["baseline"], runs[name]) for name in ("compact", "hybrid")
        },
    }
