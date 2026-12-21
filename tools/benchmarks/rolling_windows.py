"""Measure the same mix of active and idle topic windows across checkouts."""

import json
import statistics
import time
import tracemalloc
from datetime import datetime, timezone

from lens_core.metrics import WINDOW_SECONDS, TopicMeasurements

RATES = (340, 220, 200, 60, 30, 30, 20, 10, 10, 5, 5, *([1] * 8), *([0] * 70))
STAMP = datetime(2026, 1, 1, tzinfo=timezone.utc)


def fill():
    states = []
    for hz in RATES:
        state = TopicMeasurements(0)
        for i in range(1, 63 * hz + 1):
            state.receive(i / hz, 96)
        states.append(state)
    return states


def trial():
    start = time.thread_time_ns()
    states = fill()
    ready = time.thread_time_ns()
    for i in range(30):
        for state in states:
            for window in WINDOW_SECONDS:
                state.stats(
                    "/t", "rate_only", seconds=window, now=63.0 + i / 320, stamp=STAMP
                )
    return ((ready - start) / 1e6, (time.thread_time_ns() - ready) / 3e7)


def main():
    receive, stats = map(statistics.median, zip(*(trial() for _ in range(5))))
    tracemalloc.start()
    states = fill()
    retained, peak = tracemalloc.get_traced_memory()
    tracemalloc.stop()
    scan = states[RATES.index(20)]
    observed = []
    for i in range(20):
        scan.receive(63 + (i + 1) / 20, 96)
        observed.append(
            scan.stats(
                "/scan",
                "rate_only",
                seconds=1,
                now=63 + (i + 1) / 20 + 0.025,
                stamp=STAMP,
            ).msg_count
        )
    print(
        json.dumps(
            dict(
                topics=len(RATES),
                messages=sum(RATES) * 63,
                median_fill_cpu_ms=receive,
                median_snapshot_cpu_ms=stats,
                retained_bytes=retained,
                peak_bytes=peak,
                scan_20hz_count_range=[min(observed), max(observed)],
            ),
            indent=2,
        )
    )


if __name__ == "__main__":
    main()
