# Nav2 observer CPU decision

Status is accepted for continued implementation. M1.4 remains pending. The observer must stay below 5% peak of one core, at or below 150 MB RSS, and within 5% RSS growth over an uninterrupted 86,400 seconds. The configured simulation must still complete its mission and meet the finding limits. M1.3 and M1.4

| Measurement | Observed result | Implication |
| --- | --- | --- |
| Configured staged mission, production `f4b126b` | 15.797% peak CPU, 102,670,336 bytes peak RSS, 339.212 Hz mean clock, zero errors and three warnings across 16 complete observations | The production CPU result exceeds the strict budget. The profile is suitable for qualification. [Hosted results](https://github.com/DRG-X/roslens/actions/runs/49082943819) |
| Dedicated native wait set, stock mission | Executor CPU fell from 343–356 ms to 184–195 ms in about 15.3 s. Unprofiled peaks increased from 9.575–9.750% to 10.164–10.861% across a separate pair. | Work between executor and background threads also matters. [Profile](https://github.com/DRG-X/roslens/actions/runs/49081084967) · [Unprofiled comparison](https://github.com/DRG-X/roslens/actions/runs/49080171542) |
| In-process C++ clock-only sampler, stock mission | Candidate peak was 7.458–9.093% versus 6.989–7.075% production on the same runner. Clock coverage remained comparable. | A separate native clock thread does not solve the whole-process peak. [Paired comparison](https://github.com/DRG-X/roslens/actions/runs/49081883931) |
| Lifecycle prototype, configured staged mission | Median mean fell from 8.382% to 7.464%. Candidate peaks were 13.689–14.311%. All four missions succeeded with zero errors and three warnings. | Read service work on transitions and healthy reconciliation has potential. [Paired comparison](https://github.com/DRG-X/roslens/actions/runs/49083442080) |
| Combined lifecycle and wait-set prototype | Gazebo exited 255 before odometry and before observer launch. No CPU or RSS observations were taken. | Qualify simulator startup independently and retain any launch failures with the benchmark. [Failed fixture run](https://github.com/DRG-X/roslens/actions/runs/49084272857) |
| Continuous memory soak | The Cloud runtime restarted at 301.106 measured seconds after the successful mission. | Full RSS growth evidence requires a continuous Linux Docker host. [Soak command](../../fixtures/nav2/README.md#external-24-hour-soak) |

## Options

| Option | Decision |
| --- | --- |
| C++ sampler | Continue toward a shared native intake for several high-rate subscriptions. Consolidate waits and batch the transfer of sample metadata and bounded payloads to the existing Python diagnostics thread. Profile and address graph reads and service work in parallel. The combined trial verified live signal coverage and reduced mean CPU in a synthetic workload. Keep the production path while the configured mission qualification is open. |
| Lower-fidelity default | Preserve current clock, TF, graph, QoS and finding behavior. Dropping clock or TF ticks would change the evidence for discontinuity and timing checks. Optional monitoring demotion already covers discretionary payload work. |
| Revised CPU budget | Keep the approved specification. Any future revision would require declared reference hardware, reproducible comparative measurements and founder approval. |

## Shared native intake results

The opt-in candidate at `deeea17` combines serialized clock and dynamic TF subscriptions in one native RCL wait set. The observer uses bounded, batched transfers and keeps its existing diagnosis path. Five native ownership and comparison tests passed. The C++ library compiled with warnings treated as errors against the official Jazzy headers. Both DDS implementations passed an 80-idle-topic live control, including the injected backward jump, the expected TF transform, and observed rates within 8% of the independent publisher counters on every run. [Raw measurements](../../fixtures/nav2/native-intake-synthetic.json)

| Middleware | Intake | Mean CPU, two runs | Peak CPU, two runs |
| --- | --- | --- | --- |
| Fast DDS | Native | 12.937%, 11.727% | 20.808%, 16.728% |
| Fast DDS | Production | 14.136%, 18.995% | 17.503%, 50.354% |
| Cyclone DDS | Native | 14.060%, 14.614% | 24.923%, 21.334% |
| Cyclone DDS | Production | 21.301%, 31.518% | 31.722%, 46.909% |

Runs alternated native, production, production, native on the same two-core Cloud worker with real Jazzy middleware. The achieved clock send rate varied from 130 to 253 Hz under host load. These controls establish live intake equivalence for the exercised conditions. The synthetic peaks exceed 5% and do not qualify the configured Nav2 fixture. Retain the experiment on local branch `ci/nav2-native-shared`. The next short Nav2 test should compare the opt-in candidate against production on the same Docker host and collect graph, callback and background-thread phases in a separate run.

## Drain scheduling trial

The follow-up `f79d5f6` checks whether the observer can drain clock and TF only at the existing 100 ms scheduler deadline and immediately before a graph capture. This avoids repeated queue drains after unrelated executor callbacks. It was exercised on Jazzy with 80 idle topics and a 60 Hz targeted ROS log source. Runs alternated scheduled, standard, standard, scheduled independently for each middleware. [Raw measurements](../../fixtures/nav2/scheduled-drain-synthetic.json)

| Middleware | Scheduled peak CPU | Standard peak CPU |
| --- | --- | --- |
| Fast DDS | 64.568%, 45.803% | 62.256%, 50.235% |
| Cyclone DDS | 58.074%, second run failed clock coverage | 44.474%, 43.489% |

All runs observed the injected clock jump and expected TF frame. The second scheduled Cyclone DDS run observed 147.4 Hz against 163.276 Hz from the independent clock publisher counter, outside the 8% guard. The other seven runs met the rate guard on both signals and recorded 714–769 log observations. The synthetic load produced no repeatable peak improvement. Keep standard drain scheduling in production. Continue with configured mission phase measurements to distinguish endpoint capture, executor wait construction and middleware CPU.

The next trial, `f511465`, also avoids queue drains from ordinary executor callbacks unless a header sample needs the current clock. Each observed 10-second window is paired with the independent publisher's counters for that window. All eight runs kept observed clock and TF rates within 2% of the publisher, identified the injected jump and transform and recorded at least 659 log observations. [Aligned raw measurements](../../fixtures/nav2/scheduled-drain-aligned.json)

| Middleware | Scheduled peak CPU | Standard peak CPU |
| --- | --- | --- |
| Fast DDS | 61.573%, 38.903% | 111.017%, 69.953% |
| Cyclone DDS | 43.261%, 41.920% | 51.041%, 42.469% |

The high-load Fast DDS series improved both observed peaks. The Cyclone DDS ranges overlap, and the offered rates varied. The independent clock-jump fixture detected the exact two-second jump and publisher replacement in both Jazzy middleware implementations. The Cyclone DDS TF and header timing suite passed. On the Cloud worker, both standard and scheduled Fast DDS runs reported healthy-fixture timing jitter above threshold.

The configured hosted comparison at `c31f7e3` completed all four staged missions with zero errors and three warnings each. The scheduler candidate peaked at 18.224–18.739%, compared with 17.718–21.036% for production on the same runner. Median mean CPU was 11.556% for the candidate and 11.285% for production. The candidate measured 333.606–338.244 Hz on the clock. One Gazebo startup failure restarted before observer launch. The paired results show no repeatable configured improvement, so production keeps its current drain scheduling. [Configured comparison](https://github.com/DRG-X/roslens/actions/runs/49146380178/job/151182907697)

## Configured shared intake and production profile

The hosted comparison at `8f72720` exercised the shared C++ clock and TF intake on the configured mission. All four runs succeeded with zero errors and three warnings. The candidate recorded both native streams, with mean clock rates of 335.506–336.856 Hz and peak RSS at most 102,744,064 bytes. Median mean CPU fell from 12.418% to 11.765%. Candidate peaks were 18.915% and 24.158%, compared with 17.760% and 19.876% for production. The shared intake stays experimental because peak CPU did not improve consistently. [Configured comparison](https://github.com/DRG-X/roslens/actions/runs/49147634062/job/151186922128)

A separate production profile on the same runner measured 1.907 s of process CPU over 15.345 s. The observer thread used 1.464 s and other threads used 443 ms. The executor accounted for 502 ms across 798 calls. Graph capture accounted for 438 ms, including 308 ms in endpoint acquisition. Sample drains accounted for 173 ms and service polling for 122 ms. Phase timings overlap when a phase calls another instrumented phase. Prioritize the executor and graph acquisition, and measure peak CPU again without instrumentation. [Production profile](https://github.com/DRG-X/roslens/actions/runs/49147634062/job/151186922128)

## Batched graph endpoint acquisition

The optional C++ scan at `fdd37c2` batches the same RCL publisher and subscription queries across the Python boundary. Both Jazzy middleware implementations matched the production snapshot across 200 visible endpoints and preserved an observed publisher replacement with changed reliability. In six paired batches of 30 captures, median process CPU per snapshot fell from 10.350 to 4.181 ms on Fast DDS and from 10.487 to 4.458 ms on Cyclone DDS. This benchmark isolates the graph operation. [Local measurements](../../fixtures/nav2/native-graph-benchmark.json)

On the same configured hosted runner, candidate peaks were 12.202% and 12.746%, compared with 12.900% and 15.071% for the paired production runs. Median mean CPU was 7.966% compared with 8.256%. All four staged missions succeeded with zero errors and three warnings. The candidate observed 334.075–336.006 Hz on the clock and used at most 102,301,696 bytes RSS. The native acquisition marker was present throughout each candidate run with no fallback. Keep the experiment opt-in while measuring executor work and verifying the ROS ABI across supported distributions. [Configured comparison](https://github.com/DRG-X/roslens/actions/runs/49195269422/job/151339619892)

A separately instrumented candidate used 1.193 s of process CPU over 15.207 s. The observer thread used 856.4 ms and other threads used 336.3 ms. The executor used 323.66 ms across 804 calls. Graph capture used 186.068 ms, including 91.094 ms of endpoint acquisition. Service polling used 87.103 ms and sample drains used 107.276 ms. [Candidate profile](https://github.com/DRG-X/roslens/actions/runs/49195269422/job/151339619892)

## Read-only service schedule

Production `bde2f01` precomputes eligible per-node service requests when the graph changes. It preserves endpoint names and types, the refresh and timeout model, and last-record handling for duplicate names. An isolated benchmark over the recorded configured graph compared eight alternating 20,000-call batches per middleware. Median CPU per scheduler call fell from 21.792 to 10.747 μs on Fast DDS and from 20.940 to 9.513 μs on Cyclone DDS. The scope is the scheduler, with configured whole-process measurement still due. The service lifecycle controls and all nine finding deadlines passed on both Jazzy middleware implementations. [Timing evidence](../../fixtures/ws_m1_rules/TIMING.md#service-scheduling-regression)

## Dedicated observer wait set

The opt-in candidate at `44148c5` keeps the current sampling paths and graph acquisition. It dispatches ready subscriptions and read-only service replies on the observer thread, rebuilding handle lookups when the active objects change. Both Jazzy middleware implementations passed the exact two-second backward clock jump and publisher replacement controls.

The configured hosted comparison kept the native graph reader enabled in both variants. Candidate peaks were 9.752% and 9.966% compared with 12.276% and 12.940% without the dedicated wait set. Median mean CPU was 6.890% compared with 7.989%. All four missions succeeded with zero errors and three warnings. Candidate clock rates were 339.481–339.663 Hz and peak RSS was at most 102,187,008 bytes. [Configured comparison](https://github.com/DRG-X/roslens/actions/runs/49197261439/job/151346110579)

The profiling run measured 1.053 s of process CPU over 15.289 s. The observer thread used 712.4 ms and other threads used 341.0 ms. The executor used 179.1 ms across 475 calls. Graph capture used 192.3 ms, service polling used 81.7 ms, sample drains used 118.6 ms and topic statistics used 36.6 ms. [Candidate profile](https://github.com/DRG-X/roslens/actions/runs/49197261439/job/151346110579)

## Graph-notification cache

The opt-in cache at `c3832fd` polls the RCL graph guard, forces a fresh graph read at least every two seconds and regenerates independent models for each observation. Against the same dedicated wait-set and native graph baseline, median mean CPU was 6.431% versus 6.668%. Candidate peaks of 10.719% and 11.062% were below the paired baseline peaks of 11.247% and 11.626%. Both candidate runs observed the cache path, completed navigation with zero errors and three warnings, and used at most 104,058,880 bytes RSS. The cache and its compatibility qualification remain experimental. [Configured comparison](https://github.com/DRG-X/roslens/actions/runs/49197567356/job/151347119399)

## Combined native graph, passive wait set and sample worker

The configured trial at `99cd75e` retained native graph acquisition and the dedicated passive executor on both variants. Adding the native clock and TF worker lowered median mean CPU from 8.949% to 7.521%. Candidate peaks were 13.160% and 16.535% against paired baseline peaks of 16.149% and 18.020%. All four missions succeeded with zero errors and three warnings. The candidate observed 340.350–340.738 Hz on the clock and used at most 103,448,576 bytes RSS. The candidate still missed the strict peak budget. [Configured comparison](https://github.com/DRG-X/roslens/actions/runs/49237869062/job/151477006123)

A real Jazzy control inspected middleware message metadata after holding three samples for about 20 to 60 ms. Fast DDS reported distinct receive timestamps 20 to 61 ms before take. Cyclone DDS reported receive timestamps at take. Preserve per-sample observation timestamps instead of inferring timing from a delayed batch across middleware. The next trial uses one native wait set for high-rate subscriptions and low-rate Python callbacks and takes each high-rate sample when it becomes ready.

## Rolling measurements

The per-message statistics path now updates the current interval extrema without extra function calls and tests the absolute gap limit before the relative gap limit. Eight paired batches of 120,000 samples at a nominal 340 Hz took a median of 639 ns per message versus 1,044 ns for baseline. Every batch, including injected 300 ms gaps and varying message sizes, produced identical statistics and gap evidence over the 1, 10 and 60 second windows. The exact clock jump and publisher replacement controls also passed on both Jazzy middleware implementations. This is an isolated message-accounting measurement. Whole-process Nav2 peak remains open.

## Inline native wait set

At `951ca54`, three configured measurements completed. The first inline candidate peaked at 12.577%, with mean 6.636%, peak RSS 101,679,104 bytes, clock rate 330.156 Hz, zero errors and three warnings. Both worker-based baseline runs completed, with peaks of 13.751% and 13.798%. The fourth observation was never taken. Gazebo exited with status 255 twice before odometry and observer launch, including the allowed pre-observer retry. This incomplete sequence does not qualify peak or repeatability. [Hosted result](https://github.com/DRG-X/roslens/actions/runs/49239712875/job/151483009199)

The comparison harness retains individually completed observations in a final JSON report even when a later measurement fails. Incomplete reports remain nonzero and carry the failed slot, variant, attempt count and cause. A complete measured resource failure remains a valid observation.

The complete repeat at `3dcdad5` placed inline candidate peaks at 11.805–12.535% and the paired worker baseline at 11.099–11.946%. Median mean CPU was 6.276% and 6.008%, respectively. All four missions succeeded with zero errors and three warnings. One baseline launch recovered after the allowed pre-observer Gazebo retry. The trial showed no repeatable benefit from inline intake. [Complete comparison](https://github.com/DRG-X/roslens/actions/runs/50005013642/job/154140231949)

Continue from the dedicated wait-set and native graph candidate at `44148c5`. Separate wait-set registration from ready-callback CPU in the next configured phase profile. Compare any validated change against the same candidate and workload with instrumentation off.

The targeted `6c9810a` diagnostic job built the candidate but Gazebo exited 255 before odometry and observer launch. The mission timed out and emitted no executor CPU phase data. The registration, middleware wait and callback instrumentation remains available on the existing executor experiment branch. [Profiling run](https://github.com/DRG-X/roslens/actions/runs/50007683504/job/154149129745)

The bounded diagnostic at `34f9858` completed the staged mission on its first start. It measured 17 snapshots with zero errors, three warnings, 334.729 Hz mean clock rate and 103,276,544 bytes peak RSS. Over 16.308 s, the observer used 1.365 s of process CPU, including 954.2 ms on the observer thread and 410.6 ms on other threads. Graph capture used 243.5 ms across 16 captures, including 115.5 ms at endpoints and 86.8 ms at nodes. The executor used 240.8 ms across 542 calls, including 82.6 ms registering handles, 29.1 ms in middleware waits and 47.6 ms dispatching ready callbacks. Sample drains used 152.3 ms, including 140.3 ms handling 6,376 samples. Some phase timings are nested. The instrumented peak was 17.827%. Compare the direct indexed readiness check for single-subscription sampling in a separate uninstrumented run, and attribute the remaining background CPU before selecting another native trial. [Configured diagnostic](https://github.com/DRG-X/roslens/actions/runs/50361501052/job/155364453744)

`4cb3727` compared direct indexed readiness with the previous ready-list query on the same runner and with profiling off. All four configured missions succeeded at the first start with zero errors and three warnings. Candidate peaks were 17.461% and 17.989% versus 17.627% and 17.633% for the paired baseline. Median mean CPU was 8.757% for the candidate and 8.565% for the baseline. Candidate clock rates were 336.637 Hz and 340.231 Hz. Direct readiness replaces a ready-list allocation and preserved all live timing cases at `cf4931b`. This comparison showed no repeatable reduction in whole-process peak CPU. [Configured comparison](https://github.com/DRG-X/roslens/actions/runs/50363207799/job/155370422987) · [Timing regression](../../fixtures/ws_m1_rules/TIMING.md#indexed-sample-wait-set-regression)

At `9f15789`, the staged mission succeeded with zero errors, three warnings and 333.925 Hz mean clock rate. The 14.995-second phase window measured 1.574 s of process CPU, with 445.3 ms off the observer thread. Persistent Linux thread counters attributed 24 ticks to the Python sample workers and 18 to Cyclone DDS's `recvUC` thread, at 100 ticks per second. The observer thread spent 331.6 ms in graph capture, 280.4 ms in the executor and 195.5 ms draining samples. Continue by reducing the Python work per clock sample while preserving rate, byte counts, sample ordering, jumps and the detailed sample modes. Keep the fixed transport workload for the next benchmark. [Background profile](https://github.com/DRG-X/roslens/actions/runs/50364619194/job/155376096132)

The first direct-drain trial passed standalone roughly 320 Hz intake with the expected clock jump on both Jazzy middleware implementations. Its separate short-payload check failed before paired Nav2 measurements. The corrected `5206b36` trial accounts for bytes and arrival time, then rejects a serialized Clock shorter than its required fields. Both middleware implementations passed the short-frame, detail-mode, exact jump and conflicting-publisher controls. The fixed-width rate-only fast path is still experimental. [Initial run](https://github.com/DRG-X/roslens/actions/runs/50366303326/job/155381238294) · [Corrected trial](https://github.com/DRG-X/roslens/actions/runs/50366891089/job/155383254245)

The corrected uninstrumented pairing completed all four missions with zero errors and three warnings each. Candidate peaks were 18.648% and 17.043% versus 16.720% and 19.229% for the paired baseline. Median mean CPU was 10.7115% for the candidate and 10.1025% for the baseline. The final candidate recovered after one diagnosed pre-observer Gazebo exit. The standalone clock controls peaked at 4.357% and 4.408% with both middleware implementations, and the configured mission remained over budget. Keep direct clock draining experimental and measure which portion of graph capture creates the primary-thread peaks before extending native work. [Full comparison](https://github.com/DRG-X/roslens/actions/runs/50366891089/job/155383254245)

## Graph acquisition and sample workers

At `b9f3eca`, 15 graph captures consumed 206.8 ms of observer CPU over 15.067 seconds. Endpoint collection took 121.4 ms, including 42.1 ms in native acquisition and 1.8 ms in cleanup. The other 77.5 ms includes Python row iteration, decoding, model construction and sorting. Node collection took 51.1 ms, including 21.3 ms querying services, clients and actions. These are nested timings. The executor used 169.0 ms and background threads used 340.1 ms, including 200 ms in sample workers and 110 ms in Cyclone DDS recvUC at 100 ticks/s. The staged mission succeeded without retries, with zero errors and three warnings. Across 16 samples the clock averaged 340.531 Hz and never fell below 340.1 Hz. Instrumented CPU averaged 6.734% and peaked at 11.349%, with peak RSS 103,239,680 bytes. [Diagnostic job](https://github.com/DRG-X/roslens/actions/runs/50471548725/job/155733550216)

The graph and sample workers together accounted for roughly 40% of the process CPU. The paired trial combined the existing graph guard and native shared intake. It retained full-rate clock and TF timestamps, verified cache hits, and forced a new graph read at least every two seconds.

In the [shared worker and cache comparison](https://github.com/DRG-X/roslens/actions/runs/50472191110/job/155735574651), the `b9f3eca` baseline peaked at 8.805% and 9.206%, versus 9.802% and 11.119% for `abbbeaa`. All four missions succeeded without a retry. Each yielded 16 observations, zero errors and three warnings. The two candidate runs verified both native subscriptions and graph cache hits.

| Variant in execution order | CPU mean | CPU peak | Peak RSS in bytes | Mean / minimum clock Hz |
| --- | ---: | ---: | ---: | ---: |
| Candidate | 4.846% | 9.802% | 103,723,008 | 336.525 / 336.4 |
| Baseline | 5.218% | 8.805% | 101,765,120 | 337.881 / 332.9 |
| Baseline | 5.138% | 9.206% | 102,580,224 | 333.850 / 333.6 |
| Candidate | 5.569% | 11.119% | 103,567,360 | 339.375 / 339.3 |

Median mean CPU was 5.2075% for the candidate and 5.178% for the baseline. The separate sample control observed 320.708 Hz on a 320 Hz clock and 50.1 Hz on a 50 Hz TF stream. The clock jump and transform checks passed. Keep the combination experimental. The lowest configured peak remains above the strict 5% limit. Inspect per-interval phase costs and garbage collection on the dedicated executor baseline before changing scheduling.

## Verification

Use the configured comparison for both native candidates and production. Export the report with mission outcome, sampling rate, run order, startup retries, exact peaks and RSS. Run the phase comparison separately to attribute cost between graph collection, callbacks, service polls and background threads.

```sh
python3 docker/compare-nav2-observers.py BASELINE_SHA --configured
python3 docker/compare-nav2-observers.py BASELINE_SHA --configured --phase-profile
```

After checking out the local `ci/nav2-native-shared` branch, set `ROSLENS_NAV2_TRIAL_NATIVE_SAMPLES=1` and use `b1d9e59` as the baseline revision. The older wrapper ignores the opt-in flag. The candidate wrapper checks that both subscriptions use the native path.

The comparison preserves measurements from any healthy run, including those that exceed the budget. A Gazebo exit before observer startup can trigger one fresh short launch using the same image. Long soaks run once on the continuous host.

Before adoption, require equivalent sample evidence for clock replacement and jumps, TF, graph endpoints, lifecycle publisher replacement, read-only service replies, finding timing and shutdown on supported ROS and RMW combinations. Then check the exact peak on repeated unprofiled configured runs and verify the uninterrupted memory soak. [Live fixtures](../../fixtures/ws_m1_rules/) · [CI instructions](../CI.md#nav2-simulation)


## Complete service refresh cycle

The [interval diagnostic](https://github.com/DRG-X/roslens/actions/runs/50473177924/job/155738665407) at `3cab7b8` peaked at 16.853% with 36.847 ms service polling and 35.675 ms executor work in that window. A separate window included 51.4 ms in generation-two collection. The instrumented run averaged 9.892% CPU with peak RSS of 103,006,208 bytes, 338.031 Hz mean clock, zero errors and three warnings over 16 observations. The peak graph capture was in a different window from the CPU maximum. Nested timings overlap. These observations suggest two sources of bursts, without establishing their causes.

[Full refresh comparison](https://github.com/DRG-X/roslens/actions/runs/50501568052) on `ci/nav2-native-graph-executor` compares `d7c07db` to `f8bf147` over four unprofiled 70-second measurements. Check the service control and all slots before any promotion. The 47 local Nav2 checks passed. Both use the production service schedule from `036afad`, native graph acquisition and the passive executor. The candidate advances the first automatic repeat to 40–60 seconds by initial dispatch order. Manual reads, timeout retries, lifecycle deadlines and later 60-second refresh intervals are unchanged. The longer interval includes a complete cycle after warmup to expose shifted peaks. Retain the strict threshold and the separate 24-hour soak.

The [70-second comparison](https://github.com/DRG-X/roslens/actions/runs/50501568052/job/155825871554) passed service controls. Staggering first refreshes reduced paired peaks from 12.376% and 13.014% to 8.929% and 11.263%, while median mean CPU rose from 5.838% to 6.1655%. Keep `d7c07db` experimental. Record actual TF and lidar traffic and all automatic demotions on the next comparison. All four missions succeeded on their first attempts and yielded 71 observations with zero errors and three warnings. Clock means ranged from 333.794 to 339.724 Hz, with 332.7 Hz minimum and 103,542,784 bytes maximum RSS. Per-slot CPU and peak RSS in execution order follow.

| Variant | Mean CPU | Peak CPU | Peak RSS bytes |
| --- | --- | --- | --- |
| `d7c07db` | 5.998% | 8.929% | 102,879,232 |
| `f8bf147` | 5.691% | 12.376% | 102,825,984 |
| `f8bf147` | 5.985% | 13.014% | 102,912,000 |
| `d7c07db` | 6.333% | 11.263% | 103,542,784 |

A local CPython 3.12 replay of the 396,030-byte configured snapshot compared four 500-iteration parse and serialise batches. A generation-zero threshold of 12,000 eliminated collections in these short batches, but did not consistently reduce CPU time. Mean thread CPU per iteration was 13.580, 14.087, 15.633 and 16.335 ms in default, raised, raised, default order. Keep normal garbage collection and target allocation work directly.

## Static graph in the serialized observer

[Full-load comparison](https://github.com/DRG-X/roslens/actions/runs/50503284135) pairs `7eed2ca` and `7101c45` on `ci/nav2-native-graph-executor`. The writer reuses static interfaces only after checking the graph guard. On the recorded graph, reconstruction took 261–277 µs median versus 3,457–3,683 µs parsing. All 600 serializations were identical and 52 fixture tests passed. Check all four slots for peak, mean, `full_load`, `active_streams`, minimum clock, TF and lidar rates, and any demotions. Keep the trial out of production until fully qualified. Both versions retain subscriptions under CPU pressure for a controlled full-load comparison. Memory and bandwidth safeguards remain active. The same 60-second warmup, 70-second measurement and sub-5% CPU gate apply. The candidate always rescans within two seconds. Reuse applies only to the standalone JSON output, with new per-observation topic, node, clock and host state. Public Python consumers keep independent graph objects.

## Full-load writer comparison

[Configured full-load comparison](https://github.com/DRG-X/roslens/actions/runs/50503284135/job/155831128050) at `7eed2ca` measured 29.302% and 27.970% candidate peaks versus 30.076% and 25.939% controls. All four missions succeeded with zero demotions, zero errors and six warnings per slot. Keep graph reuse experimental and profile full-load intake.

| Slot | Mean CPU | Peak CPU | Peak RSS bytes | Minimum observed Hz for clock / TF / lidar | Odometry m | Startup retries |
| --- | ---: | ---: | ---: | --- | ---: | ---: |
| Template | 22.363% | 29.302% | 105455616 | 368 / 71 / 23 | 0.409 | 0 |
| Control | 22.917% | 30.076% | 105480192 | 356 / 68 / 22 | 0.416 | 1 |
| Control | 21.134% | 25.939% | 105353216 | 354 / 67 / 22 | 0.418 | 1 |
| Template | 21.481% | 27.970% | 105594880 | 370 / 71 / 23 | 0.400 | 0 |

Each slot yielded 71 samples across the 70-second test. Both variants kept the native graph scan, lean executor and full subscriptions. Median mean moved from 22.0255% to 21.922%. Older runs with automatic stream shedding cannot establish this baseline. Distinguish executor and middleware thread costs with every stream active before promoting a sampler. The rate columns use the observer's latest one-second counters. Independent comparison to the publishers and the uninterrupted 24-hour soak remain required.

## Full-load executor and rate intake

[Full-load profile](https://github.com/DRG-X/roslens/actions/runs/50504883665/job/155836115307) attributed 2.724 of 4.033 CPU seconds to the executor, including 1.238 seconds registering handles. The profiled run averaged 26.743% CPU and peaked at 29.447%. Of 8,694 callbacks through the general receive path, 3,363 were bond messages and 2,876 were IMU messages. The direct clock path bypasses that counter. There were 6,258 wait set registrations. The trial therefore moves rate-only subscriptions to one native wait set. It retains arrival time and byte count per message. Payload listeners, header latency and sampled fields retain their existing paths. Overflow fails verification.

[The first native rate control](https://github.com/DRG-X/roslens/actions/runs/50505111922/job/155837364640) failed on a negative message age. Trial [`6277f6a`](https://github.com/DRG-X/roslens/actions/runs/50659582228/job/156319133544) timestamps windows after draining. All 56 Nav2 tests passed. Check the four publisher rates, all four mission slots, warning IDs and peaks before any promotion.

## Rolling window correction

A [deterministic 20 Hz input](../../packages/lens-core/tests/test_metric_windows.py) produced counts of 21–25 in nominal one-second windows because the first 250 ms bucket included already expired messages. Treat prior reported minima as provisional. Qualification requires a fresh run on the corrected collector. All three windows now exclude arrivals at or before the cutoff. For an inter-arrival measurement, the later message determines which window receives the interval.

`uv run --locked python tools/benchmarks/rolling_windows.py` runs five batches with 89 topics, 59,094 deliveries over 63 simulated seconds and 30 sets of three-window snapshots. Replacing only the metrics module with the version from `062bbd1` yielded the following local thread CPU medians. The memory row measures Python allocations retained by the simulated collectors. Use the configured mission for actual process CPU and RSS.

| Measure | Previous | Corrected |
| --- | ---: | ---: |
| Messages in a one-second 20 Hz scan window | 21–25 | 20 |
| Fill CPU over all messages | 72.37 ms | 109.65 ms |
| CPU per snapshot | 5.719 ms | 5.373 ms |
| Retained bytes | 879,320 | 2,582,032 |

The collector retains up to 256 timestamps and lengths per 250 ms bucket, with no payloads. When a cutoff splits a denser burst, the statistic includes the entire edge bucket and explicitly sets `window_approximate`. Fully expired bursts are removed. The configured CPU and soak checks reject approximate stream evidence. Retest on live middleware before using rates as acceptance evidence.

Live snapshots include the current instant and expire the left boundary. Bag replay emits its frame before consuming records at the end tick. The left boundary must be included in replay. [Quickstart at `cb9d0ba`](https://github.com/DRG-X/roslens/actions/runs/50660895409/job/156323184310) exposed two replay regressions, one each for MCAP and SQLite. Recorded windows now retain the inclusive start using integer nanosecond subtraction before conversion. All 15 focused window and replay cases passed. [Hosted matrix at `ba560d5`](https://github.com/DRG-X/roslens/actions/runs/50661203521) passed Humble, Jazzy and Lyrical. Both Jazzy DDS implementations passed TF and all 18 timing combinations. Maxima were 32.990 s from injection, 2.995 s from eligibility and 4.997 s from acknowledged recovery.

## Serialized rate-only intake

[Full-rate trial at `6277f6a`](https://github.com/DRG-X/roslens/actions/runs/50659582228/job/156319133544) reduced peaks from 22.930% and 23.978% to 11.180% and 12.697%. Every mission had zero errors, three warnings and no demotions. The trial predates exact window boundaries. Repeat publisher controls and profile both workers on the corrected collector. M1.4 remains open.

| Slot | CPU mean | CPU peak | Peak RSS bytes | Observed min Hz for clock / TF / scan | Travel m |
| --- | ---: | ---: | ---: | --- | ---: |
| Native rates | 8.014% | 11.180% | 106131456 | 362 / 67 / 23 | 0.413 |
| Control | 18.217% | 22.930% | 105283584 | 323 / 59 / 20 | 0.418 |
| Control | 18.688% | 23.978% | 105496576 | 339 / 64 / 21 | 0.415 |
| Native rates | 8.301% | 12.697% | 106708992 | 336 / 63 / 21 | 0.412 |

Each slot produced 71 snapshots over at least 70 seconds and completed without launch retries. Both candidate slots exercised native lidar intake. The warnings were two GRAPH-007 and one GRAPH-008. The separate 80-idle-topic control measured 326.35, 51.03, 20.40 and 204.08 Hz for publishers at 319.95, 50, 20 and 200 Hz. It detected the clock jump and TF edge. The inflated counts motivate repeating this control after the window correction. Its 3.312% peak is specific to the control and cannot qualify Nav2.

## Exact-window worker profile

[The two native workers at `e48c611`](https://github.com/DRG-X/roslens/actions/runs/50661248167/job/156324314005) observed 319.823, 49.977, 20.000 and 199.992 Hz for clock, TF, lidar and IMU against the 320, 50, 20 and 200 Hz publisher targets. Both the clock reversal and TF edge survived. The control peaked at 5.595%.

The profiled mission completed with three warnings, zero errors and no demotions. Minimum measured clock, TF and scan rates were 283, 52 and 19 Hz. Its 16 observations had 12.250% mean CPU, 16.264% peak and 108,494,848 bytes peak RSS. The observer used 1.821 CPU seconds over 15.037 seconds. Receiver, rate and sample threads accounted for approximately 360, 170 and 90 ms by scheduler ticks.

| Instrumented operation | Calls | CPU ms |
| --- | ---: | ---: |
| Executor | 456 | 143.44 |
| Graph acquisition | 15 | 296.36 |
| Serialization | 30 | 94.64 |
| TF reception | 926 | 135.77 |

Registration fell to 12.81 ms versus 1,238 ms in the earlier 6,258-call executor profile. Generation-two collection consumed 50.18 ms in a single peak interval. Phase times overlap. The graph guard still required a fresh scan every measured second, and caching serialized a second graph on each miss. Keep full discovery. Test bounded XCDR1 TF decoding and then reuse read-only interfaces only after fresh evidence matches exactly. The diagnostic does not qualify CPU or stability.

## Full refresh with serialized dynamic TF

[The unprofiled run at `dffdf53`](https://github.com/DRG-X/roslens/actions/runs/50662182579/job/156327228653) completed a 0.411 m mission. Its control read 1,149 TF messages without fallback, retained the jump and edge, and measured 319.854, 50.000, 20.000 and 199.992 Hz. Control peak was 3.885%.

The configured mission had 71 observations over 70.974 seconds, minimum clock, TF and lidar rates of 299, 55 and 19 Hz, no demotions, no errors and three warnings. CPU averaged 8.419% and peaked at 13.560% of one core. Peak RSS was 107,999,232 bytes. The resource check correctly failed. This isolated run does not establish a speedup. The [next paired test](https://github.com/DRG-X/roslens/actions/runs/50662895602) compares exact endpoint reuse against this revision.
