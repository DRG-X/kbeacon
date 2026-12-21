import pytest
from velocity_mux import TWIST, VELOCITY_ROUTE, inspect_velocity_route, mux_parameters


def _fixture_endpoints():
    return {
        (topic, kind): [(node, TWIST)]
        for topic, (publisher, subscriber) in VELOCITY_ROUTE.items()
        for kind, node in (("pub", publisher), ("sub", subscriber))
    }


def test_velocity_route_preserves_smoothing_and_collision_monitoring():
    endpoints = _fixture_endpoints()
    endpoints["/cmd_vel_recovery", "pub"] *= 4
    route, problems = inspect_velocity_route(lambda *edge: endpoints[edge])
    assert problems == []
    assert route["/cmd_vel_nav"]["publishers"] == ["/twist_mux"]
    assert route["/cmd_vel_smoothed"]["publishers"] == ["/velocity_smoother"]
    assert route["/cmd_vel"]["publishers"] == ["/collision_monitor"]
    assert route["/cmd_vel"]["subscribers"] == ["/ros_gz_bridge"]
    config = mux_parameters()
    assert config["use_sim_time"] is True
    assert config["use_stamped"] is False
    inputs = config["topics"]
    assert [item["priority"] for item in inputs.values()] == [10, 20, 30]
    assert all(item["timeout"] > 0 for item in inputs.values())


@pytest.mark.parametrize(
    ("edge", "unexpected", "detail"),
    [
        (
            ("/cmd_vel", "pub"),
            [("/collision_monitor", TWIST), ("/docking_server", TWIST)],
            "/docking_server",
        ),
        (("/cmd_vel_nav", "pub"), [("/twist_mux", TWIST)] * 2, "/twist_mux"),
        (
            ("/cmd_vel_dock", "pub"),
            [("/docking_server", "geometry_msgs/msg/TwistStamped")],
            "TwistStamped",
        ),
        (("/cmd_vel_smoothed", "sub"), [], "/collision_monitor"),
    ],
)
def test_velocity_route_rejects_bypasses_and_incompatible_endpoints(
    edge, unexpected, detail
):
    endpoints = _fixture_endpoints()
    endpoints[edge] = unexpected
    _, problems = inspect_velocity_route(lambda *edge: endpoints[edge])
    assert len(problems) == 1
    assert edge[0] in problems[0]
    assert detail in problems[0]
