# PERF-005 · Pipeline latency budget exceeded

A complete correlated trace exceeds the configured end-to-end budget when its lower duration bound is strictly greater than the limit. The lower bound accounts for the uncertainty on the first and last stage timestamps. The report includes the number of confirmed overruns and the trace with the strongest measured lower bound. Evidence includes its original clock domain and exact nanosecond values.

```sh
uv run --locked lens ci pipeline capture.json --fail-on-budget
bash fixtures/ci_pipeline/run.sh
```

`--fail-on-budget` returns exit code 1 for confirmed overruns. Incomplete traces and measurements whose uncertainty crosses the budget remain visible in the waterfall. The 40-trace Jazzy and Cyclone DDS fixture verified the failing budget and a passing control. The largest relative percentile error against independent measurements was 0.677%.
