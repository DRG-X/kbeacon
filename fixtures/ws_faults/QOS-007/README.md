# QOS-007 paired observation fixture

This synthetic fixture holds the current observer projection constant across a labelled fault and a healthy or alternative-cause control. The two ground truths belong to the fixture and are withheld from the production rule evaluator. The fixture exercises the evidence boundary through the snapshot and Discovery Doctor APIs where applicable.

- Fault. The affected callback misses publications while its executor is busy.
- Control. The affected callback receives every publication while the observer sees the same graph and receive window.

The observer sees a 200 Hz publisher and matching KEEP_LAST depth-one subscription. Its own receive window covers 2,000 samples in ten seconds. The subscription graph reports QoS but carries no member of the target callback's receive history.

Run `uv run --locked pytest packages/lens-core/tests/test_rule_evidence_boundaries.py -k QOS-007`. [Rule scope](../../../docs/rules/QOS-007.md)
