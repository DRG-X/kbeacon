from math import cos, sin

from payload_footprint import (
    COSTMAPS,
    FOOTPRINT_XY,
    PADDED_RADIUS_M,
    PADDING_M,
    ROUTE_CLEARANCE_M,
    configure_footprint_padding,
    matches_padded_footprint,
)


def _padded():
    return [
        (
            x + (PADDING_M if x > 0 else -PADDING_M),
            y + (PADDING_M if y > 0 else -PADDING_M),
        )
        for x, y in FOOTPRINT_XY
    ]


def test_both_padded_costmap_footprints_fit_the_reviewed_route():
    params = {
        name: {name: {"ros__parameters": {"robot_radius": 0.22}}} for name in COSTMAPS
    }
    configure_footprint_padding(params)
    for name in COSTMAPS:
        assert params[name][name]["ros__parameters"] == {
            "robot_radius": 0.22,
            "footprint_padding": 0.01,
        }
    assert min(abs(axis) for point in FOOTPRINT_XY for axis in point) > 0.22
    assert PADDED_RADIUS_M < ROUTE_CLEARANCE_M


def test_pose_rotation_translation_and_winding_preserve_exact_geometry():
    yaw = 0.63
    world = [
        (2.1 + cos(yaw) * x - sin(yaw) * y, -4.3 + sin(yaw) * x + cos(yaw) * y)
        for x, y in _padded()
    ]
    assert matches_padded_footprint(world)
    assert matches_padded_footprint(world[1:] + world[:1])
    assert matches_padded_footprint(list(reversed(world)))


def test_unpadded_deformed_and_crossed_shapes_cannot_confirm_application():
    assert not matches_padded_footprint(list(FOOTPRINT_XY))
    first, second, third, fourth = _padded()
    assert not matches_padded_footprint([first, third, second, fourth])
    assert not matches_padded_footprint(
        [first, second, (third[0] + 0.01, third[1]), fourth]
    )
    assert not matches_padded_footprint([first, second, third])
    assert not matches_padded_footprint(
        [first, second, third, (float("nan"), fourth[1])]
    )
