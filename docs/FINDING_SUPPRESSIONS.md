# Temporary finding suppressions

Record an explicit `rule_id`, an exact entity, a reason and an expiry in `.lens/ignore.yaml`.

```yaml
version: 1
suppressions:
  - rule_id: QOS-001
    entity: /fixture_qos
    reason: Temporary migration test using deliberately mismatched QoS.
    expires_at: 2030-01-02T00:00:00Z
```

Load the file when starting the local dashboard, or pass it to a local Doctor run.

```sh
lens up --ignore-file .lens/ignore.yaml
lens doctor --snapshot capture.json --ignore-file .lens/ignore.yaml
```

A matching finding appears as **Muted** with the reason and expiry in its evidence. The health score and failure threshold use open and acknowledged findings. Suppressions expire according to the clock running Doctor or the server, including when the server is displaying a recorded capture. Expiry restores the visible lifecycle state from the observation store. [Fixture](../fixtures/suppressions/)
