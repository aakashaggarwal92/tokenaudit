# Measuring reliability and cost under failure

## Can a client distinguish a successful retry from a duplicate write?

The [telemetry pilot](../experiments/telemetry/README.md) separates measurement from prediction. We observe a single logical operation at the application, HTTP client, receiver and database. We replay eight fault scripts three times each using an isolated SQLite database per trial. The original [24 records](../experiments/telemetry/observations.json) are included.

**Measurement.** A response hook records one completed application call. Counting all 36 hooks and 39 additional attempts in retry histories yields 75 attempts. The independent server recorded 75 arrivals. Counting hooks alone as requests would miss 39/75 in this case mix. These boundaries have different meanings. This experiment did not evaluate any OpenTelemetry exporter, model SDK or vendor.

**Reproduction.** Dropping the first connection before a commit and dropping it after a commit give the same client error class, number of attempts and final status. The resulting ledger counts differ. A stable key with an enforced uniqueness constraint prevented a second row here. A different pair of cases returns HTTP 200 after four attempts in both runs, while only the fixed outer retry sends its fourth request early. Counts repeated across trials. Timings varied.

**Limits.** Neither wire counts nor SQLite rows establish billable usage. Requests that never receive a final response may lack retry history altogether. No production frequencies or model quality estimates follow from these selected cases. The serial server cannot establish behavior under simultaneous writes, stale reads or delayed completion.

### Next experiment

1. Instrument a real SDK run alongside the existing [Retry Lab](../experiments/retry-lab/README.md) receiver. Keep distinct IDs for the operation, invocation, hop and attempt. Compare like-for-like HTTP events before introducing trace sampling. A logical model span can legitimately cover several attempts.
2. Report undercounts, overcounts, unknowns, and mismatched event sequences separately per operation. Verify waits and actual downstream writes independently. Reconcile spend only where usage or billing records can be linked.
3. For a future predictor, freeze a decision time and compare task history, agent trace, transport features and state visible by that time. Withhold scenario names, future events and final ledgers. Compare successful and failed repetitions of the same task. Report calibration, lead time, false interventions and improvement over simple policies on held-out fault families.
4. Validate separately against future deployments before claiming that lab predictions transfer. The current pilot contains neither live agent trajectories nor production observations.

## Testing cheaper decisions under failure

**Question.** When does replacing a single decision in an agent reduce cost while preserving the intended final state?

### Reproduce the refund simulation

Run `python -m tokenaudit demo --html audit.html --json report.json`. Inspect [the rule simulator](../tokenaudit/demo.py), [rates](../examples/prices.json) and [baseline records](../examples/baseline.jsonl). Every order starts from a fresh ledger. A purchase made within 30 days is refundable unless it was a final sale or already refunded. The expected final ledger has exactly one refund for an eligible purchase or an existing refund, otherwise zero.

- **Baseline** checks all eligibility conditions. Following a timeout, it reads the ledger before deciding whether to retry.
- **Compact** checks only the date and repeats a timed-out write without verification. A lost acknowledgment causes duplicate refunds on ORD-003 and ORD-010. It also mishandles ORD-004 and ORD-007.
- **Hybrid** sends flagged orders for review and checks ledger state after a timeout. ORD-005 models a lost request. The write never happened, so a retry is appropriate.

The simulation assumes immediate, accurate ledger reads and serial execution. Distributed systems can have delayed commits and stale reads. A read before retry alone cannot guarantee exactly-once behavior. The experiment neither implements a payment integration nor measures the capabilities of a trained model.

### Protocol for a real study

1. Predefine task IDs, the acceptable final state, prohibited side effects and cost limits. Use isolated test services and synthetic records. Include both a request lost before commit and an acknowledgment lost after commit.
2. Record a baseline and a repeat of that baseline to measure natural variation. Pin tool versions, models, sampling settings and initial state. Keep independent repetitions grouped by original task.
3. Change one decision component. Restore the same starting snapshot and run all downstream steps again, including retries. Reusing the old tool responses after a changed decision would hide its effects.
4. Check the final state and action history independently of the model response. Record counts, wait times and prices separately. Use the same task ID and trial suffix across paired runs.
5. Compare total cost, pass rate, failed side effects, latency and cost per pass. Inspect individual regressions. For a larger study, estimate uncertainty by resampling original tasks with their paired repetitions together. Reserve unseen task families for evaluation.
6. For predictive experiments, compare a rule baseline, a simple classifier and an action-conditioned representation model. Train only on information available at decision time. Test calibration under unseen faults. Abandon the learned approach if it adds complexity without better decisions.

The demo deliberately changes multiple rules so the tradeoff is easy to see. It cannot isolate model size as the cause of a difference. The CLI compares observed results and makes no statistical or causal claim from a single pair.

## Related work

- [HTTP client spans](https://opentelemetry.io/docs/specs/semconv/http/http-spans/) describes per-attempt spans and the fallback when instrumentation cannot see attempts.
- [Disentangling Task Difficulty from Run-Level Failure](https://arxiv.org/abs/2610.05572) motivates evaluation within repeated attempts of the same task.

- [TabAgent](https://arxiv.org/abs/2602.16429) explores compact classifiers for recurring decisions.
- [IMPACT](https://arxiv.org/abs/2612.11747) examines how single-call substitutions propagate through stateful workflows.
- [Where Does Exactly-Once Live?](https://arxiv.org/abs/2609.29095) examines duplicate side effects under ambiguous failures.
- [ERP-JEPA](https://arxiv.org/abs/2612.38630) explores learned representations for predicting changes to enterprise application state.

These are research references. TokenAudit does not bundle their data or weights.
