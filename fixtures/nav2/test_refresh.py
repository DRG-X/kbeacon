"""Check the reader timing policy on ROS-free CI hosts."""

import runpy
from pathlib import Path

import pytest

first_delay = runpy.run_path(
    str(Path(__file__).parents[2] / "packages/lens-agent/lens_agent/refresh.py")
)["first_delay"]


@pytest.mark.parametrize("count", [2, 3, 26, 500])
def test_repeat_is_spread_and_never_late(count):
    nodes = [f"/node{i}" for i in range(count)]
    schedule = [(node, True, False) for node in nodes]
    schedule.insert(1, ("/lifecycle", False, True))
    delays = [first_delay(node, schedule) for node in nodes]
    assert delays[0] == 40.0
    assert delays[-1] == 60.0
    assert all(a < b for a, b in zip(delays, delays[1:]))


def test_singleton_and_service_departure():
    assert first_delay("/a", [("/a", True, True)]) == 60.0
    assert first_delay("/gone", [("/a", True, True), ("/b", True, False)]) == 60.0
