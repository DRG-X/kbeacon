"""Set and corroborate an enlarged planar clearance envelope in the fixture."""

import time
from functools import partial
from math import dist, hypot, isclose, isfinite

COSTMAPS = {"local_costmap": "odom", "global_costmap": "map"}
PADDING_M = 0.01
ROUTE_CLEARANCE_M = 0.378
_HALF_LENGTH_M = 0.24
_HALF_WIDTH_M = 0.23
_MEASUREMENT_TOLERANCE_M = 0.0005
FOOTPRINT_XY = (
    (-_HALF_LENGTH_M, -_HALF_WIDTH_M),
    (_HALF_LENGTH_M, -_HALF_WIDTH_M),
    (_HALF_LENGTH_M, _HALF_WIDTH_M),
    (-_HALF_LENGTH_M, _HALF_WIDTH_M),
)
PADDED_RADIUS_M = hypot(_HALF_LENGTH_M + PADDING_M, _HALF_WIDTH_M + PADDING_M)


def configure_footprint_padding(params: dict) -> None:
    if PADDED_RADIUS_M >= ROUTE_CLEARANCE_M:
        raise ValueError(
            "The padded payload footprint exceeds the reviewed route clearance"
        )
    for costmap in COSTMAPS:
        params[costmap][costmap]["ros__parameters"]["footprint_padding"] = PADDING_M


def matches_padded_footprint(vertices: list[tuple[float, float]]) -> bool:
    """Check the ordered polygon independently of the costmap origin and heading."""
    if len(vertices) != 4 or not all(
        isfinite(axis) for point in vertices for axis in point
    ):
        return False
    length = 2 * (_HALF_LENGTH_M + PADDING_M)
    width = 2 * (_HALF_WIDTH_M + PADDING_M)
    sizes = [dist(vertices[index], vertices[(index + 1) % 4]) for index in range(4)]
    diagonals = [dist(vertices[index], vertices[index + 2]) for index in (0, 1)]

    def equal(actual: float, expected: float) -> bool:
        return isclose(actual, expected, rel_tol=0, abs_tol=_MEASUREMENT_TOLERANCE_M)

    return any(
        all(
            equal(actual, expected)
            for actual, expected in zip(sizes, order, strict=True)
        )
        for order in ((length, width, length, width), (width, length, width, length))
    ) and all(equal(measured, hypot(length, width)) for measured in diagonals)


def apply_payload_footprint(node, deadline: float) -> dict:
    from geometry_msgs.msg import Point32, Polygon, PolygonStamped
    from rclpy import spin_once

    publishers = {
        name: node.create_publisher(Polygon, f"/{name}/footprint", 10)
        for name in COSTMAPS
    }
    sent: dict[str, int] = {}
    confirmed: dict[str, dict] = {}
    last_observed: dict[str, dict] = {}
    polygon = Polygon(points=[Point32(x=x, y=y, z=0.0) for x, y in FOOTPRINT_XY])

    def receive(message, *, costmap: str) -> None:
        if costmap not in sent:
            return
        stamp = message.header.stamp
        vertices = [(point.x, point.y) for point in message.polygon.points]
        observation = {
            "frame_id": message.header.frame_id,
            "timestamp_ns": str(stamp.sec * 1_000_000_000 + stamp.nanosec),
            "vertices_m": vertices,
        }
        last_observed[costmap] = observation
        if message.header.frame_id == COSTMAPS[costmap] and matches_padded_footprint(
            vertices
        ):
            confirmed[costmap] = observation
        else:
            confirmed.pop(costmap, None)

    for costmap in COSTMAPS:
        node.create_subscription(
            PolygonStamped,
            f"/{costmap}/published_footprint",
            partial(receive, costmap=costmap),
            10,
        )

    next_publish = 0.0
    while len(confirmed) != len(COSTMAPS):
        now = time.monotonic()
        if now >= deadline:
            missing = {
                name: last_observed.get(name)
                for name in COSTMAPS
                if name not in confirmed
            }
            raise RuntimeError(
                f"Costmaps did not corroborate the padded payload footprint: {missing}"
            )
        if now >= next_publish:
            for costmap, publisher in publishers.items():
                if costmap not in confirmed and publisher.get_subscription_count():
                    sent[costmap] = node.get_clock().now().nanoseconds
                    publisher.publish(polygon)
            next_publish = now + 0.5
        spin_once(node, timeout_sec=min(0.2, deadline - now))

    return {
        "requested_vertices_m": FOOTPRINT_XY,
        "padding_m": PADDING_M,
        "padded_enclosing_radius_m": PADDED_RADIUS_M,
        "costmaps": {
            name: {**sample, "input_published_ns": str(sent[name])}
            for name, sample in confirmed.items()
        },
    }
