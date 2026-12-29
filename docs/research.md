# Testing cheaper decisions under failure

**Question.** When does replacing a single decision in an agent reduce cost while preserving the intended final state?

## Reproduce the included experiment

Run `python -m tokenaudit demo --html audit.html --json report.json`. Inspect [the rule simulator](../tokenaudit/demo.py), [rates](../examples/prices.json) and [baseline records](../examples/baseline.jsonl). Every order starts from a fresh ledger. A purchase made within 30 days is refundable unless it was a final sale or already refunded. The expected final ledger has exactly one refund for an eligible purchase or an existing refund, otherwise zero.

- **Baseline** checks all eligibility conditions. Following a timeout, it reads the ledger before deciding whether to retry.
- **Compact** checks only the date and repeats a timed-out write without verification. A lost acknowledgment causes duplicate refunds on ORD-003 and ORD-010. It also mishandles ORD-004 and ORD-007.
- **Hybrid** sends flagged orders for review and checks ledger state after a timeout. ORD-005 models a lost request. The write never happened, so a retry is appropriate.

The simulation assumes immediate, accurate ledger reads and serial execution. Distributed systems can have delayed commits and stale reads. A read before retry alone cannot guarantee exactly-once behavior. The experiment neither implements a payment integration nor measures the capabilities of a trained model.

## Protocol for a real study

1. Predefine task IDs, the acceptable final state, prohibited side effects and cost limits. Use isolated test services and synthetic records. Include both a request lost before commit and an acknowledgment lost after commit.
2. Record a baseline and a repeat of that baseline to measure natural variation. Pin tool versions, models, sampling settings and initial state. Keep independent repetitions grouped by original task.
3. Change one decision component. Restore the same starting snapshot and run all downstream steps again, including retries. Reusing the old tool responses after a changed decision would hide its effects.
4. Check the final state and action history independently of the model response. Record counts, wait times and prices separately. Use the same task ID and trial suffix across paired runs.
5. Compare total cost, pass rate, failed side effects, latency and cost per pass. Inspect individual regressions. For a larger study, estimate uncertainty by resampling original tasks with their paired repetitions together. Reserve unseen task families for evaluation.
6. For predictive experiments, compare a rule baseline, a simple classifier and an action-conditioned representation model. Train only on information available at decision time. Test calibration under unseen faults. Abandon the learned approach if it adds complexity without better decisions.

The demo deliberately changes multiple rules so the tradeoff is easy to see. It cannot isolate model size as the cause of a difference. The CLI compares observed results and makes no statistical or causal claim from a single pair.

## Related work

- [TabAgent](https://arxiv.org/abs/2602.16429) explores compact classifiers for recurring decisions.
- [IMPACT](https://arxiv.org/abs/2612.11747) examines how single-call substitutions propagate through stateful workflows.
- [Where Does Exactly-Once Live?](https://arxiv.org/abs/2609.29095) examines duplicate side effects under ambiguous failures.
- [ERP-JEPA](https://arxiv.org/abs/2612.38630) explores learned representations for predicting changes to enterprise application state.

These are research references. TokenAudit does not bundle their data or weights.
