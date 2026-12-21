import sys
from pathlib import Path

import pytest
from lens_ci.cli import main
from lens_ci.trace import _Event, _summarize


def test_scopes_callback_handles_to_process_and_thread() -> None:
    callback = {"callback": 16}
    timeline = _summarize(
        ".",
        [
            _Event(
                "rclcpp_callback_register", 1, 1, 3, {**callback, "symbol": "timer"}
            ),
            _Event("callback_start", 100, 1, 3, {**callback, "is_intra_process": 1}),
            _Event("callback_start", 105, 1, 4, callback),
            _Event("callback_start", 110, 2, 3, callback),
            _Event("rclcpp_executor_wait_for_work", 111, 2, 3, {"timeout": -1}),
            _Event("rclcpp_executor_get_next_ready", 112, 2, 3),
            _Event("rclcpp_executor_execute", 113, 2, 3, {"handle": 20}),
            _Event("callback_end", 120, 1, 4, callback),
            _Event("callback_end", 125, 2, 3, callback),
            _Event("callback_end", 140, 1, 3, callback),
            _Event("callback_start", 145, 1, None, callback),
            _Event("callback_end", 150, 1, 3, callback),
        ],
    )
    assert timeline.event_count == 12
    assert [span.duration_ns for span in timeline.callback_spans] == [40, 15, 15]
    assert [span.symbol for span in timeline.callback_spans] == ["timer", "timer", None]
    assert timeline.callback_spans[0].intra_process is True
    assert timeline.unpaired_callback_events == 2
    assert [event.kind for event in timeline.executor_events] == [
        "wait",
        "ready",
        "execute",
    ]
    assert timeline.executor_events[0].timeout_ns == -1
    assert timeline.executor_events[2].handle == 20


def test_correlates_only_unique_topic_timestamp_pairs_and_successful_takes() -> None:
    def publisher(pid: int, topic: str) -> _Event:
        return _Event(
            "rcl_publisher_init",
            1,
            pid,
            pid,
            {"rmw_publisher_handle": 10, "topic_name": topic},
        )

    def publish(time_ns: int, pid: int, source_ns: int) -> _Event:
        return _Event(
            "rmw_publish",
            time_ns,
            pid,
            pid,
            {"rmw_publisher_handle": 10, "timestamp": source_ns},
        )

    def take(time_ns: int, source_ns: int, *, taken: int = 1) -> _Event:
        return _Event(
            "rmw_take",
            time_ns,
            3,
            3,
            {
                "rmw_subscription_handle": 10,
                "source_timestamp": source_ns,
                "taken": taken,
            },
        )

    timeline = _summarize(
        ".",
        [
            publisher(1, "/known"),
            publisher(2, "/other"),
            _Event(
                "rcl_subscription_init",
                2,
                3,
                3,
                {"rmw_subscription_handle": 10, "topic_name": "/known"},
            ),
            publish(50, 1, 101),
            publish(51, 2, 101),
            publish(52, 1, 102),
            publish(53, 1, 102),
            publish(54, 1, 104),
            take(60, 101),
            take(61, 101, taken=0),
            take(65, 102),
            take(66, 103),
            take(67, 0),
            take(68, 101),
        ],
    )
    assert len(timeline.message_observations) == 10
    assert [
        (flow.publication, flow.take, flow.elapsed_ns)
        for flow in timeline.message_flows
    ] == [
        (0, 5, 10),
        (0, 9, 18),
    ]
    assert timeline.ambiguous_takes == 1
    assert timeline.unlinked_takes == 2


def test_discontinuity_breaks_active_callback_spans() -> None:
    timeline = _summarize(
        ".",
        [
            _Event("callback_start", 100, 1, 1, {"callback": 16}),
            _Event("discarded"),
            _Event("callback_end", 140, 1, 1, {"callback": 16}),
            _Event("callback_start", 150, 1, 1, {"callback": 16}),
            _Event("callback_end", 170, 1, 1, {"callback": 16}),
        ],
    )
    assert [span.duration_ns for span in timeline.callback_spans] == [20]
    assert timeline.unpaired_callback_events == 2
    assert timeline.discard_notifications == 1


def test_trace_cli_validates_event_budget_without_writing(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    output = tmp_path / "trace.json"
    assert (
        main(["trace", str(tmp_path), "--maximum-events", "0", "--output", str(output)])
        == 4
    )
    assert not output.exists()
    if sys.platform.startswith("linux"):
        assert "maximum events must be" in capsys.readouterr().err
