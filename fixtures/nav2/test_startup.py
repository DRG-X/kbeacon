"""Check pre-observer Gazebo exit detection without a ROS installation."""

import io
from unittest.mock import Mock

import pytest
from verify import _read_gazebo_exit, _wait_for_mission

GAZEBO_EXIT = (
    "[ERROR] [gz-5]: process has died "
    "[pid 57, exit code 255, cmd 'gz sim -r -s simulation.sdf']."
)


def test_incomplete_gazebo_exit_line_is_read_after_append(tmp_path):
    path = tmp_path / "nav2.log"
    path.write_text(
        "[ERROR] [ros_gz_bridge-7]: process has died [cmd 'parameter_bridge'].\n"
        + GAZEBO_EXIT[:30],
        encoding="utf-8",
    )
    with path.open(encoding="utf-8") as reader:
        assert _read_gazebo_exit(reader) is None
        with path.open("a", encoding="utf-8") as writer:
            writer.write(GAZEBO_EXIT[30:] + "\n")
        assert _read_gazebo_exit(reader) == GAZEBO_EXIT
        assert _read_gazebo_exit(reader) is None


def test_gazebo_exit_short_circuits_mission_wait(tmp_path):
    mission = Mock()
    launch_log = io.StringIO(GAZEBO_EXIT + "\n")
    with pytest.raises(RuntimeError, match="Gazebo exited before observer startup"):
        _wait_for_mission(mission, tmp_path / "mission.json", launch_log)
    mission.poll.assert_not_called()


def test_other_launcher_errors_allow_successful_mission(tmp_path):
    report = tmp_path / "mission.json"
    report.write_text('{"status": "succeeded"}', encoding="utf-8")
    mission = Mock()
    mission.poll.return_value = None
    launch_log = io.StringIO("[ERROR] [controller_server-4]: failed request\n")
    assert _wait_for_mission(mission, report, launch_log) == {"status": "succeeded"}
