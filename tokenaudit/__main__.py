"""Command line interface for TokenAudit."""

import argparse
import json
import sys
from decimal import Decimal, InvalidOperation
from importlib.resources import files
from pathlib import Path

from .core import audit, compare, parse_otlp
from .demo import build_demo
from .telemetry import analyze_telemetry


def read_rows(path):
    text = path.read_text(encoding="utf-8")
    if path.suffix.lower() == ".jsonl":
        return [json.loads(line) for line in text.splitlines() if line.strip()]
    data = json.loads(text)
    if isinstance(data, list):
        return data
    if isinstance(data, dict) and "resourceSpans" in data:
        return parse_otlp(data)
    raise ValueError("Expected a JSON array, .jsonl or OTLP JSON object")


def render(report):
    name = "telemetry.html" if "trials" in report else "report.html"
    template = files("tokenaudit").joinpath(name).read_text(encoding="utf-8")
    # Embedded JSON must never be able to terminate its script element.
    payload = json.dumps(report, separators=(",", ":")).replace("<", "\\u003c")
    return template.replace("AUDIT_DATA", payload)


def print_summary(report):
    if "trials" in report:
        t = report["totals"]
        history = t["history"] if t["history"] is not None else "unknown"
        print(f"{len(report['trials'])} trials | {t['calls']} calls | {t['hooks']} hooks | "
              f"{history} reconstructed attempts | {t['sends']} sends | {t['arrivals']} arrivals")
        print(f"{t['flagged']} flagged trials | {t['early']} early retries | "
              f"{t['wrong_writes']} write-count violations")
        for row in report["trials"]:
            if row["issues"]:
                print(f"  {row['case']} #{row['trial']} | {', '.join(row['issues'])}")
        return
    if report.get("demo"):
        print("Synthetic refund sandbox | simulated calls and prices")
    for name, run in report["runs"].items():
        print(
            f"{name:10}  ${Decimal(run['usd']):.6f}  {run['calls']} {'call' if run['calls'] == 1 else 'calls'}  "
            f"{run['input'] + run['output']:,} tokens  {run['retries']} {'retry' if run['retries'] == 1 else 'retries'}  "
            f"{run['passed']}/{run['count']} passed  {run['unknown']} unknown"
        )
        diff = report["comparisons"].get(name)
        if diff:
            print(
                f"  Saved ${diff['saved_usd']} vs baseline | regressions: "
                + (", ".join(diff["regressions"]) or "none")
            )


def main(argv=None):
    p = argparse.ArgumentParser(prog="tokenaudit", description=__doc__)
    commands = p.add_subparsers(dest="action", required=True)
    for name in ("demo", "audit", "compare"):
        cmd = commands.add_parser(name)
        cmd.add_argument("--html", type=Path, help="write a standalone report")
        cmd.add_argument("--json", type=Path, help="write a machine-readable report")
        if name != "demo":
            cmd.add_argument("baseline", type=Path)
            cmd.add_argument("--prices", required=True, type=Path)
            cmd.add_argument("--max-usd", help="fail when total estimated USD exceeds this limit")
        if name == "compare":
            cmd.add_argument("candidate", type=Path)
            cmd.add_argument("--fail-on-regression", action="store_true")
    cmd = commands.add_parser("telemetry", help="compare client, server and ledger observations")
    cmd.add_argument("observations", type=Path, help="same-run evidence JSON from the pilot")
    cmd.add_argument("--html", type=Path, help="write an interactive offline report")
    cmd.add_argument("--json", type=Path, help="write the analysis as JSON")
    cmd.add_argument("--strict", action="store_true", help="exit 1 on any telemetry finding")
    args = p.parse_args(argv)
    try:
        outputs = [f.resolve() for f in (args.html, args.json) if f]
        inputs = [
            getattr(args, key).resolve()
            for key in ("baseline", "candidate", "prices", "observations")
            if hasattr(args, key)
        ]
        if len(set(outputs)) != len(outputs) or set(inputs).intersection(outputs):
            raise ValueError("Use distinct paths for inputs and each output")
        failed = False
        if args.action == "demo":
            report = build_demo()
        elif args.action == "telemetry":
            report = analyze_telemetry(json.loads(args.observations.read_text(encoding="utf-8")))
            failed = args.strict and report["totals"]["flagged"] > 0
        else:
            prices = json.loads(args.prices.read_text(encoding="utf-8"))
            current = audit(read_rows(args.baseline), prices)
            runs, changes = {"baseline": current}, {}
            if args.action == "compare":
                current = audit(read_rows(args.candidate), prices)
                runs["candidate"] = current
                diff = compare(runs["baseline"], current)
                changes["candidate"] = diff
                failed = args.fail_on_regression and bool(diff["regressions"])
            report = {"demo": False, "runs": runs, "comparisons": changes}
            if args.max_usd is not None:
                cap = Decimal(args.max_usd)
                if not cap.is_finite() or cap < 0:
                    raise ValueError("Expected a nonnegative, finite USD limit")
                if Decimal(current["usd"]) > cap:
                    print("Estimated cost exceeds budget", file=sys.stderr)
                    failed = True
        print_summary(report)
        if args.html:
            args.html.write_text(render(report), encoding="utf-8")
        if args.json:
            args.json.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
        return int(failed)
    except (ValueError, OSError, KeyError, TypeError, AttributeError, InvalidOperation) as exc:
        print(f"Invalid input or output: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
