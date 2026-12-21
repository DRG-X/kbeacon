# Scenario regression checks

Run a scenario driver in a local Docker image or build the same report from existing captures. A driver starts the ROS launch and optional test logic inside the container. It emits one UTF-8 JSON snapshot per line to standard output and stays running for the measurement window. A line can also be an object with `snapshot`, `findings`, `health_score`, and `pipelines` fields. The `snapshot` uses the shared contract. Send launch logs to standard error.

```bash
lens ci run --image my-ros-scenario:local --workspace . \
  --expected-node /talker --duration 60 --repetitions 3 \
  --output report.json -- python3 scenario_driver.py
```

The runner uses a locally available image, a read-only workspace mount, an isolated loopback network, and a fresh container for each repetition. The timed window starts once the requested nodes appear in a snapshot. The driver and its dependencies must be available in the image or mounted workspace. For remapped workspace permissions, `--container-user` accepts a Docker username or UID:GID.

With the workspace package installed, `--launch-file PACKAGE/launch/scenario.launch.py` derives readiness targets from supported Python, XML or YAML files inside `--workspace`. Each unconditional node needs a literal name and absolute namespace. Add `--expected-node` for other required nodes. For a launch with dynamic actions or names, supply the expected nodes explicitly. The driver runs the launch inside Docker. [Static launch fixtures](../../fixtures/ws_launch_graph/)

For reusable CI jobs, save the same settings in a local JSON file and run `lens ci run --scenario path/to/scenario.json --output report.json`.

```json
{
  "image": "my-ros-scenario:local",
  "workspace": ".",
  "argv": ["python3", "scenario_driver.py"],
  "expected_nodes": ["/talker"],
  "duration": 60,
  "repetitions": 3
}
```

Each command argument is one string. The runner defaults to the current workspace, a 60 s measurement, a 30 s readiness limit and three repetitions. Optional `readiness_timeout`, `launch_file`, `container_user` and `rule_files` use the same meanings as the CLI flags. The launch path is relative to `workspace`. The workspace and rule paths resolve from the runner's current directory.

The runner exposes the current report identifier as `ROSLENS_CI_RUN_ID`, starting at `run-1`. `bash fixtures/ci_flaky/run.sh` uses that ID to omit a disposable ROS talker on the second of three runs and verifies the reported missing observation.

`bash fixtures/ci_pipeline/run.sh` records a 40-message ROS relay through Jazzy and Cyclone DDS, then checks the pipeline CLI's percentiles against a separately sampled monotonic reference.

For offline capture, each input is an object with `run_id`, `snapshots`, and optional `findings`, `health_score`, and `pipelines`. Pass one file per repetition. When a live driver or saved capture omits `findings`, the runner evaluates the built-in snapshot rules. An explicit finding list supplies the producer's own evaluation. If the producer omits `health_score`, the report scores the distinct findings observed across the run.

```bash
lens ci run --capture run-1.json --capture run-2.json --capture run-3.json
lens ci baseline report.json --output baseline.json
lens ci compare baseline.json report.json \
  --sarif comparison.sarif --junit comparison.xml --markdown comparison.md
```

Add `--rule-file PATH` to evaluate a local YAML threshold for each snapshot in a capture or a Docker scenario. Use the same files for the baseline and candidate. [Custom rule format](../../docs/CUSTOM_RULES.md)

The default CI gates allow up to a 15% topic-rate decline and 20% pipeline p95 latency increase. New error or critical findings, findings newly escalated to those severities, and missing current measurements for gated baseline metrics also fail the comparison. Metric checks use medians across the recorded runs. Pass `--thresholds` with a JSON object to override tolerances or enable jitter, CPU, and memory gates. A regression exits with status `1`. Input or execution errors exit with status `4`.

An installed application can pass a trusted `DigestProvider` and an explicit `digest_budget_microusd` to `lens_ci.cli.main` or `register`. Passing `--ai` then lets the provider rank up to 32 anonymous facts. The adapter receives categories and numbers, and its response selects up to four references. The Markdown uses the corresponding evidence from the local comparison. The standard gate still reports its result when the provider is unavailable, exceeds the allowance, or returns invalid references. Live adapter validation remains pending. [Provider contract](src/lens_ci/digest.py)

Flakiness reports list runs where a node is missing, the measured rates that vary across runs, and changes in active findings. Snapshot topic rates are attributed to a node when it is the sole observed publisher for that topic. The variance tolerance defaults to a 15% range relative to the highest observed node rate and is configurable with `flaky_rate_spread_pct`.

## GitHub Actions integration

The composite [`action.yml`](action.yml) accepts a reviewed baseline and either a reusable scenario file or an existing report. It writes SARIF, JUnit and Markdown before applying the regression exit code. Install the `roslens` CLI and `ci` extra on the runner first. Stage the configured local image before using `scenario`. The caller owns job scheduling and artifact upload.

```yaml
- uses: ./packages/lens-ci
  with:
    baseline: baseline.json
    scenario: ci/scenario.json
    output-directory: roslens-ci
```

This invocation saves the captured run as `roslens-ci/report.json` alongside the comparison reports. To compare a saved run, supply `report: path/to/report.json` as the input. The optional `thresholds` input points to a JSON file of metric and finding tolerances. `uv run --locked pytest packages/lens-ci/tests/test_action.py` exercises the Action's shell steps, report files and regression exit codes using retained Jazzy snapshots and local Docker and `gh` substitutes.

PR comments default to off. Keep pull request checks read-only. A maintainer can use a separate `workflow_dispatch` on the default branch with `comment: 'true'`, `pull-request: '42'` (replace with the open PR number), and `pull-requests: write` permission. The Action checks the target number and same-repository origin before posting. Use only trusted source, inputs and reports in this job. Review the report for sensitive information before enabling comments. See the [synthetic regression sample](../../fixtures/ci_action/).

## Linux userspace trace import

`lens ci trace` reads a local CTF stream directory or LTTng session tree. The optional Babeltrace 2 Python bindings must be visible to the Python that runs `lens`. On Ubuntu use the distro's `python3-bt2` package and the matching distro Python. A virtual environment created with `--system-site-packages` makes those bindings visible. To record, run the ROS launch under `ros2 trace` with the ROS userspace tracepoints and the `vpid` and `vtid` contexts enabled.

```bash
lens ci trace path/to/lttng-session --output trace.json
bash packages/lens-ci/tests/verify-trace.sh
```

The JSON timelines preserve nanosecond timestamps and separate CTF sources. Each timeline includes callback spans, executor readiness, wait and execution events, and ROS middleware publication and successful take observations. Callback spans use the process, thread and callback handle. Message flows use a unique publication with the same topic and positive middleware source timestamp within the same CTF source. The report counts ambiguous matches, unmatched takes, unpaired callback markers and discard notifications. Discard notifications break pending callback spans and disable message links for that source. The default read limit is 100,000 source events and `--maximum-events` can raise it to 1,000,000. Trace reports can contain topic names, symbols and process identifiers.

The product uses the separately installed Babeltrace 2 binding and its CTF filesystem reader. RosLens contains no source from Babeltrace or LTTng. The integration fixture uses a disposable, network-isolated ROS Jazzy container. [ROS 2 tracepoints](https://github.com/ros2/ros2_tracing/blob/e19e186c3768bf8f8c86c752d4d57182dc4e68ea/tracetools/include/tracetools/tp_call.h) · [ROS context defaults](https://github.com/ros2/ros2_tracing/blob/e19e186c3768bf8f8c86c752d4d57182dc4e68ea/tracetools_trace/tracetools_trace/tools/names.py) · [Babeltrace 2 reader](https://github.com/efficios/babeltrace/blob/v2.0.5/src/bindings/python/bt2/bt2/trace_collection_message_iterator.py) · [Babeltrace 2 license and component notices](https://github.com/efficios/babeltrace/blob/v2.0.5/LICENSE)
