from copy import deepcopy
import io
import json
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path

from tokenaudit import analyze_telemetry
from tokenaudit.__main__ import main, render

SOURCE = Path("experiments/telemetry/observations.json")


class TelemetryTests(unittest.TestCase):
    def setUp(self):
        self.data = json.loads(SOURCE.read_text(encoding="utf-8"))

    def case(self, name):
        row = next(r for r in self.data["trials"] if r["case"] == name)
        return {"trials": [deepcopy(row)]}

    def test_totals_and_reproducible_demo(self):
        report = analyze_telemetry(self.data)
        self.assertEqual(report["totals"], dict(
            calls=36, hooks=36, sends=75, arrivals=75, writes=12,
            history=75, early=3, wrong_writes=3, flagged=6,
        ))
        self.assertEqual(len(report["trials"]), 24)
        self.assertEqual(render(report), Path("demo/telemetry.html").read_text(encoding="utf-8"))

    def test_evidence_takes_precedence(self):
        data = self.case("outage")
        data["trials"][0].update(header_sends=0, arrivals=0, reconstructed_attempts=0)
        row = analyze_telemetry(data)["trials"][0]
        self.assertEqual((row["history"], row["sends"], row["arrivals"]), (9, 9, 9))
        self.assertFalse(row["issues"])

    def test_same_observations_different_writes(self):
        a, b, c = [analyze_telemetry(self.case(k))["trials"][0]
                   for k in ("drop_before", "drop_after", "drop_after_keyed")]
        for key in ("client", "replies", "arrivals", "status"):
            self.assertEqual(a[key], b[key])
            self.assertEqual(b[key], c[key])
        self.assertEqual([r["writes"] for r in (a, b, c)], [1, 2, 1])
        self.assertEqual([r["issues"] for r in (a, b, c)], [[], ["Extra writes"], []])

    def test_missing_write(self):
        data = self.case("drop_before")
        data["trials"][0]["evidence"]["ledger"].clear()
        self.assertIn("Missing writes", analyze_telemetry(data)["trials"][0]["issues"])

    def test_cross_call_errors_do_not_cancel(self):
        data = self.case("outage")
        ev = data["trials"][0]["evidence"]
        ev["server"][2]["call"] = 2
        result = analyze_telemetry(data)
        self.assertEqual(result["totals"]["arrivals"], result["totals"]["history"])
        self.assertEqual(len(result["trials"][0]["issues"]), 2)

    def test_missing_history_is_unknown(self):
        data = self.case("healthy")
        del data["trials"][0]["evidence"]["responses"][0]["retry_history"]
        report = analyze_telemetry(data)
        self.assertIsNone(report["totals"]["history"])
        self.assertEqual(report["totals"]["flagged"], 1)

    def test_wait_tolerance(self):
        data = self.case("rate_wait")
        server = data["trials"][0]["evidence"]["server"]
        for gap in (969, 970):
            server[-1]["received_ms"] = server[-2]["reply_start_ms"] + gap
            self.assertEqual(analyze_telemetry(data)["totals"]["early"], int(gap < 970))

    def test_invalid_evidence(self):
        with self.assertRaises(ValueError):
            analyze_telemetry({"trials": []})
        with self.assertRaises(ValueError):
            analyze_telemetry({"trials": self.data["trials"] * 2})
        for key, value in [("ledger", None), ("responses", [{"call": True}]),
                           ("server", [{"call": 1, "received_ms": float("nan")}]),
                           ("calls", []), ("sends", [{"call": 12}])]:
            data = self.case("healthy")
            data["trials"][0]["evidence"][key] = value
            with self.assertRaises(ValueError):
                analyze_telemetry(data)

    def test_custom_contract_and_safe_render(self):
        data = self.case("healthy")
        row = data["trials"][0]
        row["case"] = "</script><svg>"
        with self.assertRaises(ValueError):
            analyze_telemetry(data)
        row["expected_writes"] = 0
        self.assertNotIn(row["case"], render(analyze_telemetry(data)))

    def test_cli(self):
        with (tempfile.TemporaryDirectory() as folder,
              redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO())):
            out = Path(folder) / "report.json"
            html = Path(folder) / "report.html"
            args = ["telemetry", str(SOURCE), "--json", str(out), "--html", str(html)]
            self.assertEqual(main(args + ["--strict"]), 1)
            self.assertEqual(json.loads(out.read_text())["totals"]["flagged"], 6)
            self.assertIn("Disconnect before commit", html.read_text(encoding="utf-8"))
            self.assertEqual(main(args), 0)
            self.assertEqual(main(["telemetry", str(SOURCE), "--html", str(SOURCE)]), 2)
            self.assertEqual(main(["telemetry", "examples/trace.json"]), 2)
            out.write_text(json.dumps(self.case("drop_after_keyed")))
            self.assertEqual(main(["telemetry", str(out), "--strict"]), 0)
