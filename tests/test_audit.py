import io
import json
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from decimal import Decimal
from pathlib import Path

from tokenaudit import audit, compare, parse_otlp
from tokenaudit.__main__ import main, render
from tokenaudit.demo import PRICES, build_demo, run


class AuditTests(unittest.TestCase):
    def setUp(self):
        self.rows = [
            {
                "id": "a",
                "ok": True,
                "calls": [
                    {
                        "model": "x",
                        "step": "route",
                        "input": 100,
                        "cached": 60,
                        "output": 20,
                        "reasoning": 10,
                        "retry": True,
                    }
                ],
            }
        ]
        self.rates = {"x": {"input": 3, "cached": 1, "output": 8}}

    def test_subsets_and_retries(self):
        data = audit(self.rows, self.rates)
        self.assertEqual(Decimal(data["usd"]), Decimal("0.00034"))
        self.assertEqual(data["retries"], 1)
        self.assertEqual(data["retry_usd"], data["usd"])

    def test_failed_attempts_count(self):
        data = audit(self.rows + [dict(self.rows[0], id="b", ok=False)], self.rates)
        self.assertEqual(Decimal(data["usd_per_pass"]), Decimal("0.00068"))

    def test_no_pass(self):
        self.rows[0]["ok"] = False
        self.assertIsNone(audit(self.rows, self.rates)["usd_per_pass"])

    def test_ungraded(self):
        del self.rows[0]["ok"]
        d = audit(self.rows, self.rates)
        self.assertEqual(d["unknown"], 1)
        self.assertIsNone(d["usd_per_pass"])
        with self.assertRaises(ValueError):
            compare(d, d)

    def test_prices(self):
        for prices in (
            {},
            {"x": {"input": 2, "output": 2}},
            {"x": {"input": "NaN", "output": 2, "cached": 0}},
            {"x": {"input": 2, "output": -1, "cached": 0}},
        ):
            with self.assertRaises(ValueError):
                audit(self.rows, prices)

    def test_invalid_counts(self):
        c = self.rows[0]["calls"][0]
        for k, v in [
            ("output", -1),
            ("input", 0.5),
            ("cached", 101),
            ("reasoning", 21),
            ("output", True),
            ("retry", "false"),
        ]:
            with self.assertRaises(ValueError):
                audit([dict(self.rows[0], calls=[{**c, k: v}])], self.rates)

    def test_bad_tasks(self):
        for rows in ([], self.rows * 2, [{"id": "a", "calls": []}], [dict(self.rows[0], ok=1)]):
            with self.assertRaises(ValueError):
                audit(rows, self.rates)

    def test_paired(self):
        baseline = audit(run("baseline"), PRICES)
        compact = audit(run("compact"), PRICES)
        hybrid = audit(run("hybrid"), PRICES)
        self.assertEqual(
            compare(baseline, compact)["regressions"], ["ORD-003", "ORD-004", "ORD-007", "ORD-010"]
        )
        self.assertEqual(len(compare(compact, baseline)["recoveries"]), 4)
        self.assertEqual(compare(baseline, hybrid)["regressions"], [])
        self.assertEqual(Decimal(compare(baseline, hybrid)["saved_usd"]), Decimal("0.086665"))
        self.assertGreater(
            hybrid["input"] + hybrid["output"], baseline["input"] + baseline["output"]
        )
        with self.assertRaises(ValueError):
            compare(baseline, audit(run("compact")[:-1], PRICES))

    def test_otlp(self):
        data = json.loads(Path("examples/trace.json").read_text())
        spans = data["resourceSpans"][0]["scopeSpans"][0]["spans"]
        spans.append(dict(spans[0], kind=2))
        d = audit(parse_otlp(data), PRICES)
        self.assertEqual(d["count"], 1)
        self.assertEqual(d["calls"], 1)
        self.assertEqual(d["cached"], 800)
        self.assertEqual(d["reasoning"], 140)
        self.assertEqual(d["passed"], 1)
        spans.append(spans[0])
        with self.assertRaises(ValueError):
            parse_otlp(data)

    def test_escape(self):
        self.rows[0]["id"] = "</script><svg onload=alert(1)>"
        d = audit(self.rows, self.rates)
        self.assertNotIn("</script><svg", render({"runs": {"baseline": d}}))

    def test_reproducible_demo(self):
        self.assertEqual(Path("demo/index.html").read_text(encoding="utf-8"), render(build_demo()))

    def test_cli(self):
        args = [
            "compare",
            "examples/baseline.jsonl",
            "examples/hybrid.jsonl",
            "--prices",
            "examples/prices.json",
            "--fail-on-regression",
        ]
        with (
            tempfile.TemporaryDirectory() as td,
            redirect_stdout(io.StringIO()),
            redirect_stderr(io.StringIO()),
        ):
            out = Path(td) / "report.json"
            self.assertEqual(main(args + ["--json", str(out)]), 0)
            self.assertEqual(json.loads(out.read_text())["runs"]["candidate"]["passed"], 12)
            self.assertEqual(main(args + ["--max-usd", "0.01"]), 1)
            self.assertEqual(main(args + ["--json", args[1]]), 2)
            args[2] = "examples/compact.jsonl"
            self.assertEqual(main(args), 1)
            self.assertEqual(main(args + ["--max-usd", "n/a"]), 2)
