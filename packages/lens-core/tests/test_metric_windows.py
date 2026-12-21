"""Rate windows must expire individual messages at the exact cutoff."""

from datetime import datetime, timezone

import pytest
from lens_core.metrics import WINDOW_SECONDS, TopicMeasurements

STAMP = datetime(2026, 1, 1, tzinfo=timezone.utc)


def stats(measurements, seconds, now):
    return measurements.stats(
        "/scan", "rate_only", seconds=seconds, now=now, stamp=STAMP
    )


@pytest.mark.parametrize("seconds", WINDOW_SECONDS)
def test_window_has_exact_count_and_bandwidth_at_all_bucket_phases(seconds):
    series = TopicMeasurements(0)
    for tick in range(1, 1301):
        # Offsets are integer multiples of 1/20 s. End the window halfway
        # between messages to avoid making the test depend on float ties.
        series.receive(tick / 20, 20 + tick % 5)
        if tick >= 1280:
            result = stats(series, seconds, tick / 20 + 0.025)
            assert result.msg_count == seconds * 20
            assert result.hz_avg == 20
            assert result.bw_bytes_s == 440
            assert result.hz_min == pytest.approx(20)
            assert result.hz_max == pytest.approx(20)


def test_boundary_is_open_on_left_and_expired_samples_do_not_prove_activity():
    series = TopicMeasurements(0)
    series.receive(1.0625, 3)
    series.receive(1.125, 5)
    assert stats(series, 1, 2.125).msg_count == 0
    assert stats(series, 1, 2.1875).bw_bytes_s == 0
    series.receive(2.25, 7)
    assert stats(series, 1, 2.25).msg_count == 1


def test_partial_bucket_excludes_old_intervals_and_preserves_gap_context():
    series = TopicMeasurements(0)
    for arrival in [1.0, 1.001, 1.125, 1.1875, 1.875]:
        series.receive(arrival, 10)
    current = stats(series, 1, 2.125)
    assert current.msg_count == 2
    assert current.hz_max == 16
    assert current.hz_min == pytest.approx(1 / 0.6875)
    assert len(current.gaps) == 1


def test_simultaneous_messages_keep_exact_bytes_and_initial_sample():
    series = TopicMeasurements(1.0)
    for size in [1, 2, 3]:
        series.receive(1.0, size)
    assert stats(series, 1, 1.5).msg_count == 3
    assert stats(series, 1, 1.5).bw_bytes_s == 12
    assert stats(series, 1, 2.0).msg_count == 0


def test_burst_edge_is_bounded_and_marked_only_when_partially_included():
    series = TopicMeasurements(0)
    for i in range(2000):
        series.receive(1 + i / 10000, 20)
    assert len(series._buckets[-1].arrivals) == 256
    fresh = stats(series, 1, 1.8)
    assert fresh.msg_count == 2000 and not fresh.window_approximate
    assert fresh.model_dump()["window_approximate"] is False
    assert stats(series, 1, 2.1).window_approximate
    expired = stats(series, 1, 2.2)
    assert expired.msg_count == 0 and not expired.window_approximate


@pytest.mark.parametrize("seconds", WINDOW_SECONDS)
def test_replay_includes_exact_start_and_excludes_the_preceding_nanosecond(seconds):
    from lens_core.models import HeaderSample

    series = TopicMeasurements(0)
    for n in (123456788, 123456789, 123456790):
        arrival = n / 1_000_000_000
        series.receive(arrival, 5)
        series.headers.append((arrival, HeaderSample(stamp_ns=n)))
    result = series.stats(
        "/scan",
        "header_latency",
        seconds=seconds,
        now=(seconds * 1_000_000_000 + 123456789) / 1_000_000_000,
        stamp=STAMP,
        inclusive_start=123456789 / 1_000_000_000,
    )
    assert result.msg_count == 2
    assert [item.stamp_ns for item in result.header_samples] == [123456789, 123456790]
