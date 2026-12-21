import sys
import time
from types import SimpleNamespace

import pytest
from mission import (
    GoalObservation,
    MissionGoal,
    _missing_stage_services,
    _start_managed_nodes,
    _wait_for_map_to_odom,
)

_LOCALIZATION_SERVICES = {
    "/lifecycle_manager_localization/manage_nodes": [
        "nav2_msgs/srv/ManageLifecycleNodes"
    ],
    "/map_server/get_state": ["lifecycle_msgs/srv/GetState"],
    "/map_server/change_state": ["lifecycle_msgs/srv/ChangeState"],
    "/amcl/get_state": ["lifecycle_msgs/srv/GetState"],
    "/amcl/change_state": ["lifecycle_msgs/srv/ChangeState"],
}


def test_goal_correlation_ignores_retained_states_and_matches_one_new_id():
    goal = MissionGoal()
    goal.receive([GoalObservation(b"retained", 990_000_000, 4)])
    goal.arm(1_000_000_000)
    goal.receive(
        [
            GoalObservation(b"retained", 990_000_000, 4),
            GoalObservation(b"old", 600_000_000, 4),
            GoalObservation(b"mission", 980_000_000, 2),
        ]
    )
    assert goal.observed == GoalObservation(b"mission", 980_000_000, 2)
    assert not goal.ambiguous

    goal.receive([GoalObservation(b"mission", 980_000_000, 4)])
    assert goal.observed == GoalObservation(b"mission", 980_000_000, 4)
    assert not goal.ambiguous


def test_new_competing_goal_invalidates_the_mission():
    goal = MissionGoal()
    goal.arm(1_000_000_000)
    goal.receive([GoalObservation(b"mission", 1_000_000_000, 2)])
    goal.receive(
        [
            GoalObservation(b"mission", 1_000_000_000, 4),
            GoalObservation(b"other", 1_100_000_000, 1),
        ]
    )
    assert goal.ambiguous


def test_localization_discovery_checks_names_and_types():
    services = _LOCALIZATION_SERVICES | {"/amcl/get_state": ["other/srv/GetState"]}
    assert _missing_stage_services(services.items(), "localization") == [
        "/amcl/get_state (lifecycle_msgs/srv/GetState)"
    ]
    assert _missing_stage_services(_LOCALIZATION_SERVICES.items(), "localization") == []


@pytest.mark.parametrize("outcome", ["success", "rejected", "timeout"])
def test_staged_startup_waits_for_discovery_and_sends_one_request(monkeypatch, outcome):
    class Request:
        STARTUP = 0

        def __init__(self, command):
            self.command = command

    services = _LOCALIZATION_SERVICES.copy()
    delayed = services.pop("/amcl/change_state")
    events = []

    def discover(node, timeout_sec):
        events.append("discovered")
        services["/amcl/change_state"] = delayed

    def send(request):
        events.append(request.command)
        return SimpleNamespace(
            done=lambda: outcome != "timeout",
            result=lambda: SimpleNamespace(success=outcome == "success"),
            cancel=lambda: events.append("cancelled"),
        )

    def create_client(kind, name):
        assert name == "/lifecycle_manager_localization/manage_nodes"
        return SimpleNamespace(call_async=send, service_is_ready=lambda: True)

    node = SimpleNamespace(
        create_client=create_client,
        destroy_client=lambda client: events.append("destroyed"),
        get_service_names_and_types=services.items,
    )
    monkeypatch.setitem(
        sys.modules,
        "nav2_msgs.srv",
        SimpleNamespace(ManageLifecycleNodes=SimpleNamespace(Request=Request)),
    )
    monkeypatch.setitem(
        sys.modules,
        "rclpy",
        SimpleNamespace(
            spin_once=discover, spin_until_future_complete=lambda *args, **kwargs: None
        ),
    )
    deadline = time.monotonic() + 5
    if outcome == "success":
        _start_managed_nodes(node, "localization", deadline)
    else:
        detail = (
            "Timed out waiting" if outcome == "timeout" else "STARTUP reported failure"
        )
        with pytest.raises(RuntimeError, match=detail):
            _start_managed_nodes(node, "localization", deadline)
    cancelled = ["cancelled"] if outcome == "timeout" else []
    assert events == ["discovered", Request.STARTUP, *cancelled, "destroyed"]


def test_localization_transform_waits_for_map_to_odom(monkeypatch):
    subscription = object()
    events = []
    callback = None

    def subscribe(kind, topic, receive, qos):
        nonlocal callback
        assert topic == "/tf"
        callback = receive
        return subscription

    def spin(node, timeout_sec):
        frames = ("odom", "map") if not events else ("map", "odom")
        events.append(frames)
        assert callback is not None
        transform = SimpleNamespace(
            header=SimpleNamespace(
                frame_id=frames[0], stamp=SimpleNamespace(sec=7, nanosec=42)
            ),
            child_frame_id=frames[1],
        )
        callback(SimpleNamespace(transforms=[transform]))

    node = SimpleNamespace(
        create_subscription=subscribe,
        destroy_subscription=lambda token: events.append(token),
    )
    monkeypatch.setitem(
        sys.modules, "tf2_msgs.msg", SimpleNamespace(TFMessage=object())
    )
    monkeypatch.setitem(
        sys.modules, "rclpy.qos", SimpleNamespace(qos_profile_sensor_data=object())
    )
    monkeypatch.setitem(sys.modules, "rclpy", SimpleNamespace(spin_once=spin))
    assert _wait_for_map_to_odom(node, time.monotonic() + 5) == "7000000042"
    assert events == [("odom", "map"), ("map", "odom"), subscription]
