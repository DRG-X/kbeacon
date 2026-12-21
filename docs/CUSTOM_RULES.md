# Local custom rules

Save each threshold rule in a YAML file such as `.lens/rules/scan-rate.yaml`. A rule compares one measured value with a fixed limit. `above` and `below` use strict comparisons, and an unavailable measurement leaves the rule silent.

```yaml
version: 1
id: CUSTOM-SCAN-RATE
title: Scan rate below the configured floor
severity: warning
metric: topic_rate_hz
topic: /scan
compare: below
limit: 10
check: Inspect the scanner publishing period and recorder load.
```

Use `topic_rate_hz`, `topic_jitter_cv` or `topic_bytes_per_second` with an exact topic name. Observer metrics use `observer_cpu_percent`, `observer_rss_bytes` or `observer_bytes_per_second` and omit `topic`. Severity can be `info`, `warning`, `error` or `critical`. IDs must be unique and start with `CUSTOM-`.

```sh
lens doctor --snapshot capture.json --rule-file .lens/rules/scan-rate.yaml
lens doctor --live --rule-file .lens/rules/scan-rate.yaml
lens up --rule-file .lens/rules/scan-rate.yaml
```

Repeat `--rule-file` to load up to 32 rules. The CLI reads the versioned YAML as data. Findings use the same evidence, severity gates and live lifecycle as the built-in rules. A running local server accepts rule files at startup.

Use the same rule files when building a regression baseline and its candidate report.

```sh
lens ci run --capture baseline-capture.json --rule-file .lens/rules/scan-rate.yaml --output baseline.json
lens ci run --capture candidate-capture.json --rule-file .lens/rules/scan-rate.yaml --output report.json
lens ci compare baseline.json report.json
```

`lens ci run --image` also evaluates the rules against the scenario's sampled snapshots after readiness. The report keeps the latest evidence for each threshold breached during the run. With an explicit rule file, CI recomputes findings with that ID from the snapshots. A new `error` or `critical` finding counts against the regression gate. [Scenario runner](../packages/lens-ci/README.md)

Trusted Python applications can pass `lens_core.rules.Rule` objects to `evaluate_snapshot(..., extra_rules=(rule,))` or to `SnapshotStore(extra_rules=(rule,))`. A rule receives a captured `RuleContext` and returns `Finding` objects. Imported application code runs under the application's own trust boundary. [Rule contract](../packages/lens-core/src/lens_core/rules/contract.py) · [Validation fixture](../fixtures/custom_rules/)
