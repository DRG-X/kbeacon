import json
from copy import deepcopy
from io import BytesIO
from types import SimpleNamespace

import pytest
import verify


@pytest.mark.parametrize(
    ("memory_bytes", "cpu_percent", "missing_metric", "clock_lost"),
    [
        (100_000_000, 1.0, None, False),
        (None, 1.0, "RSS", False),
        (100_000_000, None, "finite CPU", False),
        (100_000_000, 1.0, None, True),
    ],
)
def test_soak_records_continuous_observations(
    monkeypatch, capsys, memory_bytes, cpu_percent, missing_metric, clock_lost
):
    ticks = iter([0, 0, 1, 2, 3, 4])
    monkeypatch.setattr(verify, "time", SimpleNamespace(monotonic=lambda: next(ticks)))
    monkeypatch.setattr(verify, "WARMUP_SECONDS", 1)
    monkeypatch.setattr(verify, "SOAK_SECONDS", 3)
    snapshot = {
        "source_id": "short-soak-control",
        "ts": "2026-01-01T00:00:00Z",
        "ros_distro": "jazzy",
        "rmw": "rmw_cyclonedds_cpp",
        "domain_id": 56,
        "clock": {"clock_present": True},
        "nodes": [
            {
                "fqn": "/bt_navigator",
                "name": "bt_navigator",
                "namespace": "/",
                "lifecycle_state": "active",
            }
        ],
        "topics": [
            {
                "name": "/clock",
                "types": ["rosgraph_msgs/msg/Clock"],
                "stats": {
                    "topic": "/clock",
                    "window_s": 1,
                    "hz_avg": 330,
                    "hz_min": 330,
                    "hz_max": 330,
                    "jitter_cv": 0,
                    "bw_bytes_s": 3960,
                    "msg_count": 330,
                    "last_msg_age_ms": 2,
                    "monitor_mode": "rate_only",
                },
            },
            {
                "name": "/scan",
                "types": ["sensor_msgs/msg/LaserScan"],
                "stats": {
                    "topic": "/scan",
                    "window_s": 1,
                    "hz_avg": 10,
                    "hz_min": 10,
                    "hz_max": 10,
                    "jitter_cv": 0,
                    "bw_bytes_s": 250,
                    "msg_count": 10,
                    "last_msg_age_ms": 10,
                    "monitor_mode": "rate_only",
                },
            },
        ],
        "monitoring": {"cpu_percent": cpu_percent, "memory_bytes": memory_bytes},
    }
    transforms = deepcopy(snapshot["topics"][1])
    transforms.update(name="/tf", types=["tf2_msgs/msg/TFMessage"])
    transforms["stats"].update(topic="/tf", hz_avg=50)
    snapshot["topics"].append(transforms)
    raw = json.dumps(snapshot).encode() + b"\n"
    if clock_lost:
        silence = deepcopy(snapshot)
        silence["topics"][0]["stats"].update(
            hz_avg=0,
            hz_min=None,
            hz_max=None,
            jitter_cv=None,
            bw_bytes_s=0,
            msg_count=0,
            last_msg_age_ms=1050,
        )
        silence_bytes = json.dumps(silence).encode() + b"\n"
        observer = SimpleNamespace(stdout=BytesIO(raw * 2 + silence_bytes), pid=123)
        with pytest.raises(
            RuntimeError, match="Nav2 lost readiness during measurement"
        ):
            verify.measure(observer, verify.SOAK_SECONDS)
        return
    observer = SimpleNamespace(stdout=BytesIO(raw * 5), pid=123)

    if missing_metric is not None:
        with pytest.raises(RuntimeError, match=f"did not report {missing_metric}"):
            verify.measure(observer, verify.SOAK_SECONDS)
        return

    report = verify.measure(observer, verify.SOAK_SECONDS, report_events=True)
    assert report["active_streams"] is True
    assert report["stream_min_hz"] == {"/clock": 330, "/scan": 10, "/tf": 50}
    assert report["elapsed_seconds"] == 3
    assert report["samples"] == 4
    assert report["observer_cpu_samples"] == report["observer_rss_samples"] == 4
    assert report["observer_rss_peak_growth_percent"] == 0
    assert report["clock_min_hz"] == report["clock_mean_hz"] == 330
    lines = capsys.readouterr().out.splitlines()
    events = [
        json.loads(line.removeprefix("KBEACON_SAMPLE "))
        for line in lines
        if line.startswith("KBEACON_SAMPLE ")
    ]
    assert [row["phase"] for row in events] == ["warmup"] + ["measurement"] * 4
    assert all(row["hz"] == report["stream_min_hz"] for row in events)
    assert all(row["observer_pid"] == 123 and row["ready"] for row in events)
    assert all("findings" in row for row in events[1:])
    heartbeat = next(
        line.removeprefix("Nav2 soak ")
        for line in lines
        if line.startswith("Nav2 soak ")
    )
    assert json.loads(heartbeat) == {
        "observer_pid": 123,
        "elapsed_seconds": 0,
        "target_seconds": 3,
        "samples": 1,
        "clock_hz": 330,
        "rss_peak_bytes": memory_bytes,
    }


@pytest.mark.parametrize(
    ("cpu", "rss", "growth", "accepted"),
    [
        (4.999, 150_000_000, 5.0, True),
        (5.0, 150_000_000, 5.0, False),
        (4.999, 150_000_001, 5.0, False),
        (4.999, 150_000_000, 5.001, False),
    ],
)
def test_soak_resource_boundaries(cpu, rss, growth, accepted):
    result = {
        "active_streams": True,
        "demoted_topics": [],
        "observer_cpu_max_percent": cpu,
        "observer_rss_max_bytes": rss,
        "observer_rss_peak_growth_percent": growth,
    }
    assert verify._resources_within_budget(result, soak=True) == accepted

    if accepted:
        for changes in (
            {"active_streams": False},
            {"demoted_topics": ["/scan"]},
            {"demoted_topics": ["/odom"]},
        ):
            assert not verify._resources_within_budget({**result, **changes}, soak=True)
            assert not verify._resources_within_budget(
                {**result, **changes}, soak=False
            )


@pytest.mark.parametrize(
    "rate, count", [(0, 0), (float("nan"), 20), (10, 0), (None, 0)]
)
def test_latest_window_cannot_hide_silent_or_invalid_stream(rate, count):
    recent = SimpleNamespace(
        window_s=1, hz_avg=rate, msg_count=count, window_approximate=False
    )
    average = SimpleNamespace(
        window_s=10, hz_avg=15, msg_count=150, window_approximate=False
    )
    topic = SimpleNamespace(name="/scan", windows=[recent, average], stats=average)
    assert verify._stream_rates(SimpleNamespace(topics=[topic])) == {
        "/clock": 0.0,
        "/tf": 0.0,
        "/scan": 0.0,
    }
    topic.windows = [average]
    assert verify._stream_rates(SimpleNamespace(topics=[topic]))["/scan"] == 0.0


def test_partial_burst_estimate_cannot_qualify_native_stream():
    stats = SimpleNamespace(
        window_s=1, hz_avg=400, msg_count=400, window_approximate=True
    )
    topic = SimpleNamespace(name="/clock", windows=[stats], stats=stats)
    assert verify._stream_rates(SimpleNamespace(topics=[topic]))["/clock"] == 0.0
