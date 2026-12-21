# TIME-005 paired observation fixture

This synthetic fixture holds the current observer projection constant across a labelled fault and a healthy or alternative-cause control. The two ground truths belong to the fixture and are withheld from the production rule evaluator. The fixture exercises the evidence boundary through the snapshot and Discovery Doctor APIs where applicable.

- Fault. Both publishers stamp with a system clock that is 200 ms behind the observer. Transport delay is negligible in this example.
- Control. Both publishers run on a synchronized host and stamp data at acquisition. Sensor buffering contributes a constant 200 ms before receipt.

Two topics carry headers consistently 200 ms behind observer time. Neither the per-topic header sample nor the endpoint graph establishes a remote host identity or the time spent between header stamping and arrival.

Run `uv run --locked pytest packages/lens-core/tests/test_rule_evidence_boundaries.py -k TIME-005`. [Rule scope](../../../docs/rules/TIME-005.md)
