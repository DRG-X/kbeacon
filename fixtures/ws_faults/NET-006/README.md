# NET-006 paired observation fixture

This synthetic fixture holds the current observer projection constant across a labelled fault and a healthy or alternative-cause control. The two ground truths belong to the fixture and are withheld from the production rule evaluator. The fixture exercises the evidence boundary through the snapshot and Discovery Doctor APIs where applicable.

- Fault. The affected DDS stream uses Wi-Fi and correlated retransmissions stall delivery.
- Control. The DDS stream uses Ethernet and a blocked application sender creates the same receiver cadence while unrelated Wi-Fi traffic changes the aggregate counters.

A large RELIABLE data stream stalls while host Wi-Fi and Ethernet byte counters advance. Paired multicast and UDP control probes both succeed. Those probes and aggregate counters reveal neither the DDS data path nor its fragmentation or retry state.

Run `uv run --locked pytest packages/lens-core/tests/test_rule_evidence_boundaries.py -k NET-006`. [Rule scope](../../../docs/rules/NET-006.md)
