# Trace format and accounting

Run commands from the repository root. The [example price file](../examples/prices.json) contains fictional rates. Replace them with the rates applicable to your model version, region and service tier.

## Normalized task records

Use a JSON array or a file ending in `.jsonl` with one complete task object per line. Use the same stable ID across runs. A retry belongs inside the original task.

```json
{"id":"case-01","ok":true,"calls":[{"step":"route","model":"small-demo","input":1000,"cached":400,"output":100,"reasoning":40,"retry":false}]}
```

| Field | Meaning |
| --- | --- |
| id | Unique nonempty task ID. Include the trial number for repeated experiments. |
| ok | Boolean verified outcome. Missing or null means ungraded. |
| calls | Nonempty array in execution order. |
| step, model | Nonempty strings. The model must match a price key exactly. |
| input, output | Nonnegative integer totals, including the subsets below. |
| cached | Cached reads included in input. Defaults to zero. |
| reasoning | Reasoning tokens already in output. Defaults to zero. |
| retry | Boolean marking a repeated call. Defaults to false. |

Prices are nonnegative USD per million tokens with up to six decimal places. Supply input and output rates for each model and a cached rate for any cache hits. The engine rejects missing rates, duplicate task IDs, invalid counts and subsets larger than their totals. Extra fields in normalized records are ignored.

## Worked example

For the record above, small-demo costs $0.50 per million fresh input, $0.10 per million cached reads and $1.50 per million output. Cost in USD is:

```text
((1000 - 400) × 0.50 + 400 × 0.10 + 100 × 1.50) / 1,000,000 = 0.000490
```

The 40 reasoning tokens are already included in the 100 output tokens. A retry is counted once in total cost. Retry cost is the subset flagged by the caller. Bills may include other charges. This version excludes cache writes, tools, fixed fees, batch discounts and tiered pricing. Normalize upstream or exclude unsupported workloads.

**USD per pass** divides all estimated spending, including failed tasks, by observed successes. The metric is unavailable with any missing outcomes or zero passes. JSON monetary fields are decimal strings. The HTML rounds them for display. A comparison reports baseline cost minus candidate cost, per-ID regressions and recoveries. A budget applies to the whole candidate run or the single audited run.

## OTLP JSON subset

See [one exported client span](../examples/trace.json). Use a single OTLP JSON object containing resourceSpans → scopeSpans → spans. The parser reads client spans only (kind 3 or SPAN_KIND_CLIENT), preserves export order and selects spans with reported token usage.

| Attribute | Destination |
| --- | --- |
| gen_ai.response.model or gen_ai.request.model | model |
| gen_ai.usage.input_tokens | input |
| gen_ai.usage.output_tokens | output |
| gen_ai.usage.cache_read.input_tokens | cached |
| gen_ai.usage.reasoning.output_tokens | reasoning |
| tokenaudit.task_id or span traceId | id |
| tokenaudit.step or span name | step |
| tokenaudit.ok | Verified final task outcome, boolean on at least one included span per graded task |
| tokenaudit.retry | Explicit boolean retry annotation |

A span with neither input nor output usage is skipped. A span with just one usage count is rejected. Duplicate traceId/spanId pairs, inconsistent outcome labels and nonzero cache creation counts are rejected. Attributes use stringValue, intValue or boolValue. The tokenaudit.* fields are local conventions. An HTTP 200 or OK span status cannot establish a business outcome.

Export one layer of client instrumentation. If both a proxy and an SDK report the same invocation with different span IDs, the tool cannot deduplicate those automatically. Check for sampling, missing failed calls, provider-specific token semantics and absent cache counts. A traceId generated separately on each run needs a stable tokenaudit.task_id for comparison.

## Privacy

The CLI reads local files. No network calls or prompt content are necessary for core analysis. Generated HTML contains its report data and runs its script inline without external dependencies. Remove sensitive model names, step labels, order IDs and trace IDs before sharing. Store private inputs in a separate folder or the ignored local/ directory. Never include customer data, secrets or full production exports in issues.
