from pathlib import Path
from subprocess import CompletedProcess

import pytest
from lens_workspace import _rosdep, scan_workspace

_FIXTURE = Path(__file__).resolve().parents[3] / "fixtures" / "ws_rosdep"
_MISSING = "roslens_fixture_missing_rosdep_key"
_UNMAPPED = "roslens_fixture_other_platform"
_SENTINELS = "#ROSDEP[rclcpp]\n#apt\nros-jazzy-rclcpp\n#ROSDEP[cmake]\n#apt\ncmake\n"


def test_rosdep_confirms_keys_and_leaves_local_and_conditional_dependencies_alone(
    tmp_path, monkeypatch
):
    executable = tmp_path / "rosdep"
    executable.write_bytes(b"")
    executable.chmod(0o700)
    monkeypatch.setenv("PATH", str(tmp_path))
    monkeypatch.setenv("ROS_HOME", str(tmp_path / "ros"))
    monkeypatch.delenv("AMENT_PREFIX_PATH", raising=False)
    calls = []

    def resolve(args, **options):
        assert options["cwd"] == "/"
        assert "PYTHONPATH" not in options["env"]
        assert options["env"]["ROS_DISTRO"] == "jazzy"
        assert args[:6] == [
            str(executable),
            "--sources-cache-dir",
            str(tmp_path / "ros" / "rosdep" / "sources.cache"),
            "--rosdistro=jazzy",
            "--os=ubuntu:noble",
            "resolve",
        ]
        calls.append(args[6:])
        output = (
            _SENTINELS
            + f"#ROSDEP[ninja-build]\n#apt\nninja-build\n#ROSDEP[{_MISSING}]\n"
        )
        if _UNMAPPED in args:
            return CompletedProcess(
                args,
                1,
                output + f"#ROSDEP[{_UNMAPPED}]\n",
                f"\nERROR: No definition of [{_UNMAPPED}] for OS [ubuntu]\n",
            )
        return CompletedProcess(
            args, 1, output, f"ERROR: no rosdep rule for '{_MISSING}'\n"
        )

    monkeypatch.setattr(_rosdep.subprocess, "run", resolve)
    report = _rosdep.diagnose_rosdep(scan_workspace(_FIXTURE), "jazzy")
    assert not report.issues
    assert calls == [
        ["rclcpp", "cmake", "ninja-build", _MISSING, _UNMAPPED],
        ["rclcpp", "cmake", "ninja-build", _MISSING],
    ]
    assert [
        (item.code, item.line, item.col, item.repair) for item in report.diagnostics
    ] == [
        ("DEP-005", 10, 3, ()),
        ("DEP-005", 11, 3, ()),
    ]


@pytest.mark.parametrize(
    "response",
    [
        CompletedProcess([], 1, "", "rosdep cache not initialized\n"),
        CompletedProcess(
            [],
            1,
            _SENTINELS.replace("ros-jazzy-rclcpp", "ros-humble-rclcpp")
            + f"#ROSDEP[{_MISSING}]\n",
            f"ERROR: no rosdep rule for '{_MISSING}'\n",
        ),
        CompletedProcess(
            [],
            1,
            _SENTINELS + f"#ROSDEP[{_MISSING}]\n",
            f"ERROR: no rosdep rule for '{_MISSING}'\nWARNING: cache could not be loaded\n",
        ),
        CompletedProcess(
            [], 1, _SENTINELS, f"ERROR: no rosdep rule for '{_MISSING}'\n"
        ),
    ],
)
def test_rosdep_uncertain_response_cannot_prove_absence(response):
    with pytest.raises(ValueError):
        _rosdep._parse_resolution(response, ("rclcpp", "cmake", _MISSING), "jazzy")


def test_rosdep_command_under_workspace_root_is_not_eligible(tmp_path, monkeypatch):
    executable = tmp_path / "rosdep"
    executable.write_bytes(b"")
    executable.chmod(0o700)
    monkeypatch.setenv("PATH", str(tmp_path))
    failures, issue = _rosdep._lookup([_MISSING], "jazzy", tmp_path)
    assert failures == {}
    assert issue == "An installed rosdep executable could not be located"
