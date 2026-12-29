"""Validate normalized task rows, price calls, and compare matched tasks."""

from decimal import Decimal, InvalidOperation


def _text(value, field):
    if not isinstance(value, str) or not value.strip() or not value.isprintable():
        raise ValueError(f"Expected a printable, nonempty {field}")
    return value


def _count(value, field):
    if type(value) is not int or value < 0 or value > 10**12:
        raise ValueError(f"{field} must be an integer in [0, 10^12]")
    return value


def _rate(value):
    try:
        price = Decimal(str(value))
    except InvalidOperation:
        raise ValueError("Expected a decimal price per million tokens") from None
    if not price.is_finite() or not 0 <= price <= 10**7 or price.as_tuple().exponent < -6:
        raise ValueError("Price must be finite in [0, 10^7] with at most six decimal places")
    return price


def _call(item, prices):
    if not isinstance(item, dict):
        raise TypeError("Each call must be an object")
    model = _text(item.get("model"), "model")
    step = _text(item.get("step"), "step")
    counts = {k: _count(item.get(k), k) for k in ("input", "output")}
    counts.update({k: _count(item.get(k, 0), k) for k in ("cached", "reasoning")})
    if counts["cached"] > counts["input"] or counts["reasoning"] > counts["output"]:
        raise ValueError("cached and reasoning must be subsets of input and output")
    rate = prices.get(model)
    if model not in prices:
        raise ValueError(f"Missing price for model {model!r}")
    if not isinstance(rate, dict):
        raise TypeError("Expected an object for model prices")
    cost = (counts["input"] - counts["cached"]) * _rate(rate.get("input")) + counts[
        "output"
    ] * _rate(rate.get("output"))
    if counts["cached"]:
        cost += counts["cached"] * _rate(rate.get("cached"))
    retry = item.get("retry", False)
    if type(retry) is not bool:
        raise ValueError("retry must be boolean")
    return {
        "step": step,
        "model": model,
        **counts,
        "retry": retry,
        "usd": format(cost / 1_000_000, "f"),
    }


def audit(rows, prices):
    """One row per task. A missing outcome stays unknown throughout the audit."""
    if not isinstance(prices, dict):
        raise TypeError("Expected a JSON price map")
    tasks = {}
    totals = dict.fromkeys(("input", "cached", "output", "reasoning", "calls", "retries"), 0)
    total = retry_cost = Decimal(0)
    for i, row in enumerate(rows, 1):
        if not isinstance(row, dict):
            raise TypeError(f"Row {i} must be an object")
        key = _text(row.get("id"), "task id")
        if key in tasks:
            raise ValueError(f"Duplicate task id {key!r}")
        ok = row.get("ok")
        if ok is not None and type(ok) is not bool:
            raise ValueError(f"Outcome for {key} must be true, false or null")
        if not isinstance(row.get("calls"), list) or not row["calls"]:
            raise ValueError(f"Task {key} needs at least one call")
        calls = [_call(c, prices) for c in row["calls"]]
        cost = sum(Decimal(c["usd"]) for c in calls)
        total += cost
        for call in calls:
            for k in ("input", "cached", "output", "reasoning"):
                totals[k] += call[k]
            totals["calls"] += 1
            if call["retry"]:
                totals["retries"] += 1
                retry_cost += Decimal(call["usd"])
        tasks[key] = {"ok": ok, "usd": format(cost, "f"), "calls": calls}
    if not tasks:
        raise ValueError("No tasks found")
    passed = sum(t["ok"] is True for t in tasks.values())
    unknown = sum(t["ok"] is None for t in tasks.values())
    return {
        **totals,
        "count": len(tasks),
        "passed": passed,
        "unknown": unknown,
        "usd": format(total, "f"),
        "retry_usd": format(retry_cost, "f"),
        "usd_per_pass": format(total / passed, "f") if passed and not unknown else None,
        "tasks": tasks,
    }


def compare(baseline, candidate):
    """Compare known results. Improvements never cancel out individual regressions."""
    base, alt = baseline["tasks"], candidate["tasks"]
    if base.keys() != alt.keys():
        raise ValueError("Both runs must have exactly the same task IDs")
    if baseline["unknown"] or candidate["unknown"]:
        raise ValueError("Comparison needs verified outcomes for every task")
    return {
        "regressions": sorted(i for i in base if base[i]["ok"] and not alt[i]["ok"]),
        "recoveries": sorted(i for i in base if not base[i]["ok"] and alt[i]["ok"]),
        "saved_usd": format(Decimal(baseline["usd"]) - Decimal(candidate["usd"]), "f"),
    }


def _attrs(span):
    supported = {"stringValue", "intValue", "boolValue"}
    result = {}
    for a in span.get("attributes", []):
        for kind, value in a["value"].items():
            if kind in supported:
                if kind == "intValue" and isinstance(value, str):
                    value = int(value)
                result[a["key"]] = value
    return result


def parse_otlp(data):
    """Read OTLP JSON trace export. Count only client spans reporting GenAI usage."""
    groups, seen = {}, set()
    for resource in data["resourceSpans"]:
        for scope in resource.get("scopeSpans", []):
            for span in scope.get("spans", []):
                if span.get("kind") not in (3, "SPAN_KIND_CLIENT"):
                    continue
                attrs = _attrs(span)
                if not any(
                    k in attrs for k in ("gen_ai.usage.input_tokens", "gen_ai.usage.output_tokens")
                ):
                    continue
                trace = _text(span.get("traceId"), "traceId")
                identity = trace, _text(span.get("spanId"), "spanId")
                if identity in seen:
                    raise ValueError("Duplicate usage span")
                seen.add(identity)
                key = _text(attrs.get("tokenaudit.task_id", trace), "task id")
                task = groups.setdefault(key, {"id": key, "calls": []})
                if "tokenaudit.ok" in attrs:
                    ok = attrs["tokenaudit.ok"]
                    if type(ok) is not bool or ("ok" in task and ok != task["ok"]):
                        raise ValueError("Expected consistent boolean task outcomes")
                    task["ok"] = ok
                if attrs.get("gen_ai.usage.cache_creation.input_tokens", 0):
                    raise ValueError("Cache writes require separate pricing. Normalize manually.")
                task["calls"].append(
                    {
                        "model": attrs.get("gen_ai.response.model")
                        or attrs.get("gen_ai.request.model"),
                        "step": attrs.get("tokenaudit.step", span.get("name")),
                        "input": attrs.get("gen_ai.usage.input_tokens"),
                        "output": attrs.get("gen_ai.usage.output_tokens"),
                        "cached": attrs.get("gen_ai.usage.cache_read.input_tokens", 0),
                        "reasoning": attrs.get("gen_ai.usage.reasoning.output_tokens", 0),
                        "retry": attrs.get("tokenaudit.retry", False),
                    }
                )
    return list(groups.values())
