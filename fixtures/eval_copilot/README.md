# Local Copilot evaluation

Run from the repository root.

```sh
uv run --locked python fixtures/eval_copilot/evaluate.py
```

The corpus combines the original 30 recorded-fixture cases with 80 independently labelled cases across 15 synthetic mixed-fault and boundary snapshots. It covers QoS policy compatibility, graph routes, service and action availability, clock setup, transform topology, performance, and logs. Boundary cases exercise infinite and unobserved QoS deadlines, action type mismatches, confirmed and inconclusive discovery, exact nanosecond offsets, slow transforms, learned versus configured rates, separate bandwidth windows, and distro and time-window filters on logs.

The evaluator runs the normal rule engine and the local Copilot. It compares the top answer with the expected rule and checks required entities, evidence fragments, and exact values in cited rows. An abstention must acknowledge missing evidence without citing a finding or suggesting a fix. Every diagnostic section must retain the observed finding text and cite evidence that belongs to that finding. The evaluator counts unknown structured entities and names in rendered text, times Explain cases, and reports tool calls, provider calls and cost.

The gate requires at least 100 cases with unique IDs and distinct questions per scenario. A drop of more than three percentage points from the 100% local reference fails the run for both overall and diagnostic-only accuracy. Missing required evidence, unsupported claims, external use, and median Explain latency above 12 seconds also fail the gate. The result is JSON so it can be captured by local or authorized CI runs.

The verified local run passed all 110 cases, including 57 diagnoses across 31 distinct rules and 53 abstentions. Required evidence recall was 100%, with zero unknown entities, tool calls, provider calls or spend. Median Explain latency was 0.114 ms over 20 cases in the deterministic engine. Provider evaluation, latency over the web or network, and generated-patch quality remain pending.

## Anthropic Messages evaluation

The wire rehearsal runs all 110 labelled cases, including 53 abstentions. For each ranked diagnosis the mock requests health scores, the scoped guide, a bounded transform tree, QoS comparison or statistics window, and finding evidence in sequence before submitting its selection. A missing usage count stops further requests, retains the conservative reservation and fails the gate. One cross-source question exercises the local privacy boundary. The other cases go through the Messages tool protocol, the scope validator and the evidence validator using a deterministic mock.

```sh
uv run --locked python fixtures/eval_copilot/evaluate_anthropic.py --mock \
  --output "$(mktemp -d)/mock"
```

The live runner accepts a JSON file with separate `ask` and `explain` routes. Each route has `model`, `input_usd_per_million` and `output_usd_per_million` fields. Use an authorized model ID and current standard API prices. The configuration can also set `cache_prompt`, `timeout_s` and `daily_cap_microusd`. Authentication comes from `ANTHROPIC_API_KEY` in the process environment. The file holds no credentials.

Once live requests and a total spend cap are approved, run from a terminal with the API key loaded through the local secret store.

```sh
uv run --locked python fixtures/eval_copilot/evaluate_anthropic.py \
  --live-config ./approved-models.json \
  --cap-microusd "$APPROVED_CAP_MICROUSD" \
  --output "$(mktemp -d)/live"
```

The estimate reserves the largest configured route price across every allowed turn and stops the run before egress when it exceeds the cap. Every approved live request displays its exact JSON body before transmission. The private output contains the measured report, per-case results and request audit. The gates include at least 60 provider-answered cases, overall and diagnostic top-one accuracy, full required-evidence recall, zero unobserved entities and median Explain latency at most 12 seconds. A mock timing or spend figure provides no live latency or billing evidence.

The evaluator always calls the selected transport for eligible requests, bypassing the CLI's local explanation cache. It records reported Anthropic prompt cache creation and read tokens separately. A call with unreported usage fails the evaluation cost gate. Prompt cache hits depend on the configured model's minimum prefix length and must be verified in a live run.
