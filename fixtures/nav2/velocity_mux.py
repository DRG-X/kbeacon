"""Expected command route for the opt-in Jazzy Nav2 multiplexer."""

from collections.abc import Callable, Iterable

TWIST = "geometry_msgs/msg/Twist"
_INPUTS = {
    "controller": ("/cmd_vel_controller", "/controller_server", 10),
    "recovery": ("/cmd_vel_recovery", "/behavior_server", 20),
    "docking": ("/cmd_vel_dock", "/docking_server", 30),
}
VELOCITY_ROUTE = {
    **{topic: (publisher, "/twist_mux") for topic, publisher, _ in _INPUTS.values()},
    "/cmd_vel_nav": ("/twist_mux", "/velocity_smoother"),
    "/cmd_vel_smoothed": ("/velocity_smoother", "/collision_monitor"),
    "/cmd_vel": ("/collision_monitor", "/ros_gz_bridge"),
}


def mux_parameters() -> dict:
    return {
        "use_sim_time": True,
        "use_stamped": False,
        "topics": {
            name: {"topic": topic, "timeout": 0.25, "priority": priority}
            for name, (topic, _, priority) in _INPUTS.items()
        },
    }


def inspect_velocity_route(
    endpoints: Callable[[str, str], Iterable[tuple[str, str]]],
) -> tuple[dict[str, dict[str, list[str]]], list[str]]:
    """Check the exact endpoint owners and type on each edge of the route."""
    route: dict[str, dict[str, list[str]]] = {}
    problems = []
    for topic, (publisher, subscriber) in VELOCITY_ROUTE.items():
        edges: dict[str, list[str]] = {}
        route[topic] = edges
        types: set[str] = set()
        for kind, label, owner in (
            ("pub", "publishers", publisher),
            ("sub", "subscribers", subscriber),
        ):
            observed = sorted(endpoints(topic, kind))
            edges[label] = [name for name, _ in observed]
            types.update(message_type for _, message_type in observed)
            # Each behavior plugin advertises its own publisher under the same node.
            recovery = kind == "pub" and topic == "/cmd_vel_recovery"
            if set(observed) != {(owner, TWIST)} or (
                not recovery and len(observed) != 1
            ):
                problems.append(
                    f"{topic} {label}: expected {owner} ({TWIST}), got {observed}"
                )
        edges["types"] = sorted(types)
    return route, problems
