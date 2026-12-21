"""Bounded rolling statistics for live and recorded ROS messages."""

from __future__ import annotations

import math
from array import array
from bisect import bisect_right
from collections import deque
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from statistics import quantiles

from lens_core.models import Gap, HeaderSample, Latency, MonitorMode, TopicStats

WINDOW_SECONDS = (1, 10, 60)
_MIN_GAP_SECONDS = 0.25
_BUCKET_SECONDS = 0.25
_MAX_EDGE_SAMPLES = 256
_RETAIN_BUCKETS = math.ceil(max(WINDOW_SECONDS) / _BUCKET_SECONDS) + 1


@dataclass(slots=True)
class _Bucket:
    index: int
    count: int = 0
    byte_count: int = 0
    interval_count: int = 0
    interval_sum: float = 0.0
    interval_squared_sum: float = 0.0
    least_interval: float = math.inf
    greatest_interval: float = 0.0

    # Complete buckets only need totals. A cutoff may split any retained
    # bucket, so retain compact timing and length metadata, never payloads.
    arrivals: array[float] = field(default_factory=lambda: array("d"))
    sizes: array[int] = field(default_factory=lambda: array("Q"))
    last: float = -math.inf

    def record(self, now: float, size: int, interval: float | None) -> None:
        self.last = now
        if self.count < _MAX_EDGE_SAMPLES:
            self.arrivals.append(now)
            self.sizes.append(size)
        self.add(size, interval)

    def after(self, cutoff: float) -> tuple[_Bucket | None, bool]:
        if self.last <= cutoff:
            return None, False
        if self.arrivals[0] > cutoff:
            return self, False
        if self.count > _MAX_EDGE_SAMPLES:
            # Retain full accounting in an exceptional burst, and explicitly
            # mark the potentially overlapping edge for downstream gates.
            return self, True
        start = bisect_right(self.arrivals, cutoff)
        partial = _Bucket(self.index)
        previous = self.arrivals[start - 1]
        for i in range(start, self.count):
            arrival = self.arrivals[i]
            partial.add(self.sizes[i], arrival - previous)
            previous = arrival
        return partial, False

    def add(self, size: int, interval: float | None) -> None:
        self.count += 1
        self.byte_count += size
        if interval is not None and interval > 0:
            self.interval_count += 1
            self.interval_sum += interval
            self.interval_squared_sum += interval * interval
            if interval < self.least_interval:
                self.least_interval = interval
            if interval > self.greatest_interval:
                self.greatest_interval = interval


class TopicMeasurements:
    """Collect byte counts and timing without retaining received message bodies."""

    def __init__(self, start: float):
        self.start = start
        self.last_arrival: float | None = None
        self._baseline: float | None = None
        self._observed_periodic = False
        self._buckets: deque[_Bucket] = deque(maxlen=_RETAIN_BUCKETS)
        self._gaps: deque[tuple[float, float]] = deque(maxlen=16)
        self.headers: deque[tuple[float, HeaderSample]] = deque(maxlen=600)

    def receive(self, now: float, size: int) -> None:
        index = int(now / _BUCKET_SECONDS)
        if not self._buckets or self._buckets[-1].index != index:
            self._buckets.append(_Bucket(index))
        previous = self.last_arrival
        self.last_arrival = now
        interval = now - previous if previous is not None else None
        self._buckets[-1].record(now, size, interval)
        if interval is not None and interval > 0:
            if (
                self._baseline is not None
                and previous is not None
                and interval > _MIN_GAP_SECONDS
                and interval > 3 * self._baseline
            ):
                self._gaps.append((previous, now))
            else:
                self._baseline = (
                    interval
                    if self._baseline is None
                    else 0.9 * self._baseline + 0.1 * interval
                )

    def stats(
        self,
        topic: str,
        mode: MonitorMode,
        *,
        seconds: int,
        now: float,
        stamp: datetime,
        inclusive_start: float | None = None,
    ) -> TopicStats:
        # Live snapshots include arrivals through now. Replay frames are emitted
        # before the end tick and include their exact start. Convert that start
        # to the preceding representable float for the shared strict comparison.
        cutoff = (
            now - seconds
            if inclusive_start is None
            else math.nextafter(inclusive_start, -math.inf)
        )
        index = int(cutoff / _BUCKET_SECONDS)
        coverage = max(0.001, min(seconds, now - self.start))
        messages = byte_count = interval_count = 0
        total = squared = greatest = 0.0
        least = math.inf
        approximate = False
        for bucket in reversed(self._buckets):
            if bucket.index < index:
                break
            if bucket.index == index:
                edge, approximate = bucket.after(cutoff)
                if edge is None:
                    break
                bucket = edge
            messages += bucket.count
            byte_count += bucket.byte_count
            interval_count += bucket.interval_count
            total += bucket.interval_sum
            squared += bucket.interval_squared_sum
            if bucket.least_interval < least:
                least = bucket.least_interval
            if bucket.greatest_interval > greatest:
                greatest = bucket.greatest_interval
        mean = total / interval_count if interval_count else None
        jitter = None
        if mean is not None and interval_count > 1:
            squared_mean = squared / interval_count
            jitter = math.sqrt(max(0.0, squared_mean - mean * mean)) / mean
        if jitter is not None and jitter <= 0.12 and interval_count >= 12:
            self._observed_periodic = True
        headers = [sample for arrival, sample in self.headers if arrival > cutoff]
        delays = [
            (sample.clock_ns - sample.stamp_ns) / 1e6
            for sample in headers
            if sample.clock_ns is not None and sample.stamp_ns > 0
        ]
        latency = None
        if delays:
            percentiles = (
                quantiles(delays, n=100, method="inclusive")
                if len(delays) > 1
                else delays * 99
            )
            latency = Latency(
                p50=percentiles[49], p95=percentiles[94], p99=percentiles[98]
            )
        return TopicStats(
            topic=topic,
            monitor_mode=mode,
            window_s=seconds,
            window_approximate=approximate,
            hz_avg=messages / coverage,
            hz_min=(1 / greatest) if interval_count else None,
            hz_max=(1 / least) if interval_count else None,
            jitter_cv=jitter,
            bw_bytes_s=byte_count / coverage,
            msg_count=messages,
            last_msg_age_ms=(now - self.last_arrival) * 1000
            if self.last_arrival is not None
            else None,
            gaps=[
                Gap(
                    start=stamp - timedelta(seconds=now - start),
                    end=stamp - timedelta(seconds=now - end),
                )
                for start, end in self._gaps
                if end > cutoff
            ],
            latency_ms=latency,
            header_samples=headers,
            periodic=True if self._observed_periodic else None,
            message_period_ms=mean * 1000 if mean is not None else None,
        )
