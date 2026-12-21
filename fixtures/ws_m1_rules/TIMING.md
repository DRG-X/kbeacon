# Live finding timing

The isolated fixture creates and removes synthetic DDS endpoints, services and duplicate node names. It sends no command data. The detection deadline is five seconds from eligibility. A direct fault becomes eligible at acknowledged injection. An absence fault becomes eligible after its full rule window, and GRAPH-007 becomes eligible on the third consecutive request timeout. Each opening records both elapsed time since acknowledged injection and elapsed time since eligibility. Each recovery restores the healthy graph and resolves the original finding ID within ten seconds of acknowledged recovery.

```sh
ROSLENS_RULE_SUITE=timing bash fixtures/ws_m1_rules/run.sh jazzy \
  rmw_fastrtps_cpp rmw_cyclonedds_cpp
```

All nine Jazzy fixtures met both deadlines on Fast DDS and Cyclone DDS at `d7066c2`. Each column reports time from injection to opening, time from eligibility to opening and time from recovery to resolution. The total includes discovery and each full absence window. [Hosted verification](https://github.com/DRG-X/roslens/actions/runs/49006734942) · Rule thresholds

| Rule | Eligibility | Fast DDS injection / eligibility / recovery | Cyclone DDS injection / eligibility / recovery |
| --- | --- | ---: | ---: |
| QOS-001 | direct injection | 2.808 s / 2.808 s / 4.959 s | 2.810 s / 2.810 s / 4.961 s |
| GRAPH-003 | direct injection | 2.958 s / 2.958 s / 4.961 s | 2.958 s / 2.958 s / 4.961 s |
| GRAPH-004 | direct injection | 2.962 s / 2.962 s / 4.963 s | 2.964 s / 2.964 s / 4.966 s |
| GRAPH-005 | direct injection | 2.963 s / 2.963 s / 4.965 s | 2.962 s / 2.962 s / 4.965 s |
| GRAPH-006 | direct injection | 2.967 s / 2.967 s / 4.969 s | 2.969 s / 2.969 s / 4.971 s |
| GRAPH-001 | 10s continuous absence | 12.972 s / 2.007 s / 4.973 s | 12.973 s / 2.006 s / 4.975 s |
| GRAPH-002 | 30s continuous absence | 32.982 s / 2.012 s / 4.983 s | 32.984 s / 2.012 s / 4.985 s |
| GRAPH-008 | 10s continuous absence | 12.987 s / 2.007 s / 4.988 s | 12.988 s / 2.007 s / 4.991 s |
| GRAPH-007 | 3 consecutive request timeouts | 13.987 s / 2.884 s / 4.995 s | 13.990 s / 2.883 s / 4.997 s |

The absence checks require a continuous matching condition and verify that the finding stays closed through the full rule window. The GRAPH-007 case advertises a new node without an executor, then attaches the executor for recovery. The fixture measures eligibility when the observer records the third timed-out request, then requires a successful parameter read and resolution of the original finding. Waiting for discovery without a submitted request leaves the timeout streak clear.

All 18 middleware and rule combinations passed again at `a7a6a4a`. Cyclone DDS GRAPH-002 had the longest total at 32.988 s from injection and 2.015 s from eligibility. Cyclone DDS GRAPH-003 had the longest post-gate latency at 2.995 s from both injection and eligibility, and the longest recovery at 4.997 s. [Repeat verification](https://github.com/DRG-X/roslens/actions/runs/49012155947/job/150754271757)

## Service scheduling regression

All nine rules met both deadlines on each Jazzy middleware implementation at `bde2f01` in the isolated Jazzy environment. The longest injection-to-opening time was 33.015 s. The longest eligibility-to-opening time was 2.993 s, and the longest recovery-to-resolution time was 5.021 s.

| Rule | Eligibility | Fast DDS injection / eligibility / recovery | Cyclone DDS injection / eligibility / recovery |
| --- | --- | ---: | ---: |
| QOS-001 | direct injection | 2.752 s / 2.752 s / 4.951 s | 2.639 s / 2.639 s / 5.002 s |
| GRAPH-003 | direct injection | 2.958 s / 2.958 s / 4.972 s | 2.979 s / 2.979 s / 4.939 s |
| GRAPH-004 | direct injection | 2.960 s / 2.960 s / 4.968 s | 2.967 s / 2.967 s / 4.969 s |
| GRAPH-005 | direct injection | 2.976 s / 2.976 s / 4.982 s | 2.890 s / 2.890 s / 4.954 s |
| GRAPH-006 | direct injection | 2.993 s / 2.993 s / 4.975 s | 2.976 s / 2.976 s / 4.972 s |
| GRAPH-001 | 10s continuous absence | 13.010 s / 2.040 s / 4.932 s | 12.979 s / 2.012 s / 4.982 s |
| GRAPH-002 | 30s continuous absence | 33.015 s / 2.032 s / 4.962 s | 33.004 s / 2.029 s / 4.958 s |
| GRAPH-008 | 10s continuous absence | 12.970 s / 2.014 s / 4.980 s | 12.961 s / 2.011 s / 4.972 s |
| GRAPH-007 | 3 consecutive request timeouts | 13.980 s / 2.878 s / 5.021 s | 13.958 s / 2.877 s / 4.978 s |

## Experimental graph cache and wait set

The combination at `c3832fd` met both deadlines in all nine live cases on each Jazzy middleware implementation. The candidate used the native graph reader, dedicated wait set and graph notification cache. These measurements qualify finding timing on the experiment.

| Rule | Eligibility | Fast DDS injection / eligibility / recovery | Cyclone DDS injection / eligibility / recovery |
| --- | --- | ---: | ---: |
| QOS-001 | direct injection | 2.656 s / 2.656 s / 4.979 s | 2.672 s / 2.672 s / 4.975 s |
| GRAPH-003 | direct injection | 2.980 s / 2.980 s / 5.010 s | 2.959 s / 2.959 s / 4.980 s |
| GRAPH-004 | direct injection | 2.955 s / 2.955 s / 4.934 s | 2.987 s / 2.987 s / 4.984 s |
| GRAPH-005 | direct injection | 2.989 s / 2.989 s / 4.993 s | 2.987 s / 2.987 s / 4.996 s |
| GRAPH-006 | direct injection | 2.978 s / 2.978 s / 4.946 s | 2.992 s / 2.992 s / 4.997 s |
| GRAPH-001 | 10s continuous absence | 12.962 s / 2.008 s / 4.965 s | 12.949 s / 2.011 s / 4.957 s |
| GRAPH-002 | 30s continuous absence | 33.008 s / 2.050 s / 4.947 s | 32.989 s / 2.032 s / 4.989 s |
| GRAPH-008 | 10s continuous absence | 12.957 s / 2.016 s / 4.963 s | 13.007 s / 2.022 s / 4.960 s |
| GRAPH-007 | 3 consecutive request timeouts | 13.962 s / 2.870 s / 5.031 s | 13.957 s / 2.889 s / 4.956 s |

## Indexed sample wait-set regression

At `cf4931b`, all nine rules passed on both Jazzy middleware implementations. The longest injection-to-opening time was 32.982 s, with the full 30-second absence window included. The longest eligibility-to-opening time was 3.000 s and the longest acknowledged recovery-to-resolution time was 4.995 s. [Private Jazzy run](https://github.com/DRG-X/roslens/actions/runs/50363428051/job/155372233974)

| Rule | Eligibility | Fast DDS injection / eligibility / recovery | Cyclone DDS injection / eligibility / recovery |
| --- | --- | ---: | ---: |
| QOS-001 | direct injection | 2.840 s / 2.840 s / 4.991 s | 2.856 s / 2.856 s / 4.957 s |
| GRAPH-003 | direct injection | 2.980 s / 2.980 s / 4.982 s | 2.982 s / 2.982 s / 4.985 s |
| GRAPH-004 | direct injection | 2.994 s / 2.994 s / 4.995 s | 2.960 s / 2.960 s / 4.960 s |
| GRAPH-005 | direct injection | 2.984 s / 2.984 s / 4.987 s | 2.986 s / 2.986 s / 4.987 s |
| GRAPH-006 | direct injection | 3.000 s / 3.000 s / 4.952 s | 2.964 s / 2.964 s / 4.965 s |
| GRAPH-001 | 10s continuous absence | 12.954 s / 2.007 s / 4.955 s | 12.969 s / 2.007 s / 4.970 s |
| GRAPH-002 | 30s continuous absence | 32.963 s / 2.012 s / 4.964 s | 32.982 s / 2.015 s / 4.981 s |
| GRAPH-008 | 10s continuous absence | 12.967 s / 2.007 s / 4.968 s | 12.984 s / 2.007 s / 4.985 s |
| GRAPH-007 | 3 consecutive request timeouts | 13.966 s / 2.882 s / 4.974 s | 13.986 s / 2.883 s / 4.991 s |

## Experimental inline native sample intake

At `951ca54`, a 100 Hz disposable clock kept the native inline path active while running the full timing suite. Both Jazzy middleware implementations met the deadlines in all nine cases. The maxima were 33.058 s from injection, 3.011 s from eligibility and 5.136 s after acknowledged recovery. [Load fixture](https://github.com/DRG-X/roslens/blob/8d5337a/fixtures/nav2/native_samples/verify_timing_under_load.py)

| Rule | Eligibility | Fast DDS injection / eligibility / recovery | Cyclone DDS injection / eligibility / recovery |
| --- | --- | ---: | ---: |
| QOS-001 | direct injection | 2.749 s / 2.749 s / 4.945 s | 2.650 s / 2.650 s / 4.984 s |
| GRAPH-003 | direct injection | 2.959 s / 2.959 s / 4.964 s | 2.966 s / 2.966 s / 5.013 s |
| GRAPH-004 | direct injection | 2.961 s / 2.961 s / 4.978 s | 2.960 s / 2.960 s / 4.959 s |
| GRAPH-005 | direct injection | 2.948 s / 2.948 s / 5.009 s | 2.948 s / 2.948 s / 4.970 s |
| GRAPH-006 | direct injection | 2.944 s / 2.944 s / 4.994 s | 2.985 s / 2.985 s / 4.973 s |
| GRAPH-001 | 10s continuous absence | 13.024 s / 2.030 s / 4.978 s | 12.977 s / 2.015 s / 4.984 s |
| GRAPH-002 | 30s continuous absence | 33.006 s / 2.029 s / 5.040 s | 33.058 s / 2.077 s / 4.941 s |
| GRAPH-008 | 10s continuous absence | 12.989 s / 2.033 s / 5.136 s | 14.010 s / 3.011 s / 4.965 s |
| GRAPH-007 | 3 consecutive request timeouts | 14.062 s / 3.011 s / 5.099 s | 13.986 s / 2.908 s / 5.102 s |

## Production rolling windows at ba560d5

[The Jazzy run](https://github.com/DRG-X/roslens/actions/runs/50661203521/job/156324650233) passed all 18 combinations. Each cell retains total time from acknowledged injection, time after eligibility and resolution time from acknowledged recovery. The absence and timeout windows contribute to the first value.

| Rule | Eligibility | Fast DDS injection / eligibility / recovery | Cyclone DDS injection / eligibility / recovery |
| --- | --- | ---: | ---: |
| QOS-001 | direct injection | 2.836 s / 2.836 s / 4.987 s | 2.814 s / 2.814 s / 4.965 s |
| GRAPH-003 | direct injection | 2.958 s / 2.958 s / 4.961 s | 2.978 s / 2.978 s / 4.979 s |
| GRAPH-004 | direct injection | 2.990 s / 2.990 s / 4.991 s | 2.968 s / 2.968 s / 4.969 s |
| GRAPH-005 | direct injection | 2.963 s / 2.963 s / 4.966 s | 2.982 s / 2.982 s / 4.984 s |
| GRAPH-006 | direct injection | 2.995 s / 2.995 s / 4.997 s | 2.974 s / 2.974 s / 4.975 s |
| GRAPH-001 | 10s continuous absence | 13.001 s / 2.007 s / 4.952 s | 12.977 s / 2.007 s / 4.980 s |
| GRAPH-002 | 30s continuous absence | 32.960 s / 2.011 s / 4.961 s | 32.990 s / 2.013 s / 4.991 s |
| GRAPH-008 | 10s continuous absence | 12.965 s / 2.007 s / 4.966 s | 12.995 s / 2.006 s / 4.996 s |
| GRAPH-007 | 3 consecutive request timeouts | 13.964 s / 2.883 s / 4.972 s | 13.997 s / 2.883 s / 4.953 s |
