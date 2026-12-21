# Generated bag fixtures

Generate deterministic Jazzy-compatible MCAP and SQLite rosbag2 files locally.

```sh
uv run --locked python fixtures/bags/generate.py /tmp/roslens-bags
uv run --locked lens bag analyze /tmp/roslens-bags/signals_fault.mcap \
  --cache /tmp/roslens-bag-cache --use-sim-time \
  --reference /tmp/roslens-bags/signals_healthy.mcap
```

The generated healthy and fault bags cover paired controls for pose speed and covariance growth, TF parent changes and staleness, simulated-clock resets, missing reference topics, and payload size outliers. The basic sample omits `/clock` and exercises the explicit simulated-time requirement. The existing anomaly bags contain timestamp ordering issues, a sustained rate reduction, a gap, a NaN value and an invalid payload.

Both `anomalies.mcap` and `anomalies_sqlite` report the four-second `/dropout` gap and the `/flow` drop from 4 Hz to 1 Hz at five seconds. The healthy signal recordings stay clear of both diagnostics. [Gap rule](../../docs/rules/BAG-001.md) · [Rate rule](../../docs/rules/BAG-002.md)

Analyze `timestamp_offsets.mcap` or `timestamp_offsets_sqlite` to check three headers ahead of and three behind log time. Their mean offset is zero. The `/header_order` topic has one header reversal and one repeat with monotonic log times and subthreshold offsets. The controls include offsets one nanosecond inside the threshold, two isolated outliers, repeated unset header stamps and an unreadable header between two otherwise reversed stamps. An eight-second offset on `/large_mean` raises its mean to one second. [BAG-003 evidence](../../docs/rules/BAG-003.md)

Use repeatable `--expect-topic` arguments to specify a recording profile directly. `lens bag report` takes the same options for its offline reports. The local findings and report APIs accept repeatable `expected_topic`, `use_sim_time`, and an optional `reference_bag_id` from the active session.

Use `--expect-vary /sequence:data` on `flatline_fault.mcap` to check the constant-value branch of BAG-004. The paired MCAP and SQLite fixtures also include changing UInt64 controls that exercise precision above JavaScript's safe integer range. The same field selection is available in the Bags view and the `expected_vary` API parameter. [Constant signal evidence](../../docs/rules/BAG-004.md)

Pose and payload thresholds are fixed defaults. TF analysis groups observations by topic and child frame to identify parent changes, reversed dynamic stamps and missing periodic updates.

Analyze `tf_parents_fault.mcap` or `tf_parents_fault_sqlite` to check for a child with different parents on the matching static and dynamic TF topics. The fault cases include a dynamic observation after the static assignment and an equal-time pair recorded in dynamic-first order. The healthy recordings also check independent namespaces and a static assignment recorded after the last dynamic update. [TF rule evidence](../../docs/rules/BAG-006.md)

## Local recording questions

```sh
uv run --locked lens bag ask /tmp/roslens-bags/sample.mcap \
  'What was the mean /reading:reading between 0.5 and 2 seconds?' \
  --cache /tmp/roslens-bag-cache
uv run --locked pytest -q -s packages/lens-bags/tests/test_questions.py
```

Name a single absolute topic or numeric field selector. The local adapter supports topic message counts, rates, first and last timestamps, recorded gap counts, and finite numeric field counts, extrema, means, population standard deviations and percentiles. Ranges are relative to the start of the recording. The upper bound is exclusive. `After` excludes the specified instant, while `since` includes it. A gap counts when both observations bounding it fall in the queried interval. Percentiles use linear interpolation over finite values.

Each answer includes the exact query and cited range in nanoseconds, plus a measurement trace. For extrema and first or last messages, the cited range is the observed timestamp. For aggregate values, it covers the observations used in the calculation. Queries without observations cite the requested window. The adapter declines unsupported requests, such as causal questions, thresholds, implied selectors and multiple topics.

In the dashboard's Bags view, index the sample and use **Ask about this recording**. An evidence button selects the cited topic and time interval on the timeline. **How I computed this** shows the local bag query. The same-origin HTTP response carries nanoseconds as strings so JavaScript retains exact times.

After **Analyze findings**, the timeline marks finding times for the selected topic. **Show on timeline** selects the finding's topic and its exact evidence interval. The jump includes the last flagged message and moves keyboard focus to the timeline heading. **Show full timeline** clears the interval filter. [Dashboard fixture](../../packages/web/tests/dashboard.spec.mjs)

Open `rosout.mcap` or `rosout_sqlite` to see red `/rosout` error and fatal markers over any topic's timeline. **Recorded log errors** lists the first 100 matching messages in the current interval, including separate messages that share a timestamp. Select an error to switch to `/rosout` at that exact log timestamp and move keyboard focus to the timeline. The local index stores bounded excerpts and uses the recorder's log time for markers. Existing recordings rebuild their index on the next open. [Dashboard fixture](../../packages/web/tests/dashboard.spec.mjs)

HTML, Markdown and PDF incident reports include up to 100 recorded error and fatal events. Shared reports display only the severity and exact recording timestamp for each log event. The in-app timeline provides the message excerpts for local investigation.

The [27 hand-labelled questions](questions.json) use the sample recording's four `/reading` messages and one `/status` message. Labels include the expected operation, value and evidence span. The test scores the same labels separately against MCAP and SQLite. The browser test verifies the timeline jump and no network requests beyond the local fixture. Provider quality and general free-text coverage have separate acceptance evidence.

## Dense recording plot

```sh
npm run build --prefix packages/web
ROSLENS_BAG_VOLUME=1 ROSLENS_CHROMIUM=/usr/bin/chromium \
  npm run test:browser --prefix packages/web -- bag-plot-performance.spec.mjs
```

Chromium indexes a generated 100,000-sample MCAP and plots `/wave:data` through the normal dashboard API. The 2,000-point response preserves both extrema in their common time bucket, with exact timestamp strings. The test verifies canvas painting, sample selection by pointer and a 100 ms keyboard interaction budget.

## Compare recordings

Index `sample.mcap` and `sqlite` in Bags. Choose the baseline under **Indexed recording**, then select the other recording under **Compare recordings**. Start alignment uses elapsed time from each start. Event alignment accepts one absolute timestamp in nanoseconds from each recording. Both compare only the overlapping range. Optional numeric selectors separated by spaces add signal statistics.

```sh
uv run --locked lens bag diff /tmp/roslens-bags/sample.mcap /tmp/roslens-bags/sqlite \
  --fields /reading:reading --cache /tmp/roslens-bag-cache
npm run test:browser --prefix packages/web -- bag-comparison.spec.mjs
```
