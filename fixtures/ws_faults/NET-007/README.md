# NET-007 paired observation fixture

This synthetic fixture holds the current observer projection constant across a labelled fault and a healthy or alternative-cause control. The two ground truths belong to the fixture and are withheld from the production rule evaluator. The fixture exercises the evidence boundary through the snapshot and Discovery Doctor APIs where applicable.

- Fault. The affected DDS participant selects the administrative link instead of the declared robot network.
- Control. The participant selects the intended link while the administrative link remains active.

The local host lists two interfaces. A probe explicitly selects the expected link and succeeds. That probe tests the RosLens socket, which is independent of the DDS participant's selected locators.

Run `uv run --locked pytest packages/lens-core/tests/test_rule_evidence_boundaries.py -k NET-007`. [Rule scope](../../../docs/rules/NET-007.md)
