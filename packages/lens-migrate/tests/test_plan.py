from pathlib import Path

import pytest
from lens_migrate import SUPPORTED_PAIRS, plan_migration, render_report


def package(root: Path, dependencies: str = "") -> Path:
    package_path = root / "src" / "example"
    package_path.mkdir(parents=True)
    (package_path / "package.xml").write_text(
        '<package format="3">\n<name>example</name>\n<version>0.0.1</version>\n'
        "<description>Isolated test</description>\n"
        '<maintainer email="test@example.org">Tester</maintainer>\n<license>MIT</license>\n'
        f"{dependencies}\n</package>\n",
        encoding="utf-8",
    )
    return package_path


def test_jazzy_includes_preserve_source_and_leave_conditional_for_review(
    tmp_path: Path,
) -> None:
    folder = package(tmp_path)
    cpp = folder / "node.cpp"
    source = (
        b'#include "tf2_eigen/tf2_eigen.h"\r\n'
        b"#include <rclcpp/qos_event.hpp>\r\n"
        b"// #include <tf2_bullet/tf2_bullet.h>\r\n"
        b'const char *example = R"doc(\r\n#include <tf2_kdl/tf2_kdl.h>\r\n)doc";\r\n'
        b"#if !__has_include(<tf2_sensor_msgs/tf2_sensor_msgs.hpp>)\r\n"
        b"#include <tf2_sensor_msgs/tf2_sensor_msgs.h>\r\n#endif\r\n"
    )
    cpp.write_bytes(source)
    plan = plan_migration(tmp_path, "humble", "jazzy")
    assert cpp.read_bytes() == source
    assert [(item.rule_id, item.disposition, item.line) for item in plan.findings] == [
        ("HJ-TF2-HEADERS", "auto_fixable", 1),
        ("HJ-RCLCPP-EVENT-HEADER", "auto_fixable", 2),
        ("HJ-TF2-HEADERS", "needs_review", 8),
    ]
    [preview] = plan.diffs
    assert preview.package == "example"
    assert preview.path == "src/example/node.cpp"
    assert '+#include "tf2_eigen/tf2_eigen.hpp"\r\n' in preview.diff
    assert "+#include <rclcpp/event_handler.hpp>\r\n" in preview.diff
    assert "+#include <tf2_sensor_msgs/tf2_sensor_msgs.hpp>" not in preview.diff
    assert all(item.source_url.startswith("https://") for item in plan.findings)


def test_lyrical_reports_manifest_and_cmake_migrations_with_exact_locations(
    tmp_path: Path,
) -> None:
    folder = package(
        tmp_path,
        "<!-- <depend>actionlib_msgs</depend> -->\n"
        "<depend>fastrtps</depend>\n<exec_depend>rmw_fastrtps_cpp</exec_depend>\n"
        "<exec_depend>actionlib_msgs</exec_depend>",
    )
    (folder / "CMakeLists.txt").write_text(
        "# ament_target_dependencies(comment rclcpp)\n"
        "#[=[\nfind_package(fastrtps REQUIRED)\n]=]\n"
        "find_package (\n  fastrtps REQUIRED)\n\n"
        "ament_target_dependencies(example rclcpp)\n"
        "set(CMAKE_CXX_STANDARD 17)\n"
        'message("\nfind_package(fastrtps REQUIRED)\n")\n',
        encoding="utf-8",
    )
    plan = plan_migration(tmp_path, "jazzy", "lyrical")
    assert not plan.diffs
    assert [
        (Path(item.path).name, item.line, item.rule_id) for item in plan.findings
    ] == [
        ("CMakeLists.txt", 5, "JL-FASTDDS-PACKAGE"),
        ("CMakeLists.txt", 8, "JL-AMENT-TARGET-DEPENDENCIES"),
        ("CMakeLists.txt", 9, "JL-CXX20"),
        ("package.xml", 8, "JL-FASTDDS-PACKAGE"),
        ("package.xml", 10, "JL-ACTIONLIB-MSGS"),
    ]
    report = render_report(plan)
    assert "Needs review" in report and "Manual changes" in report
    assert "JL-ACTIONLIB-MSGS" in report
    assert "ros2_documentation" in report


def test_source_scope_skips_symlink_and_unreadable_text(tmp_path: Path) -> None:
    root = tmp_path / "workspace"
    folder = package(root)
    outside = tmp_path / "outside.cpp"
    outside.write_text("#include <tf2_eigen/tf2_eigen.h>\n", encoding="utf-8")
    (folder / "outside.cpp").symlink_to(outside)
    (folder / "invalid.cpp").write_bytes(b"\xff\xfe\n")
    plan = plan_migration(root, "humble", "jazzy")
    assert not plan.findings and not plan.diffs
    assert [issue.path for issue in plan.issues] == ["src/example/invalid.cpp"]
    assert "UTF-8" in plan.issues[0].detail


def test_humble_launch_and_parameter_migrations_have_source_anchors(
    tmp_path: Path,
) -> None:
    folder = package(tmp_path)
    launch = folder / "launch"
    launch.mkdir()
    launch_source = (
        "from ament_index_python.packages import get_package_share_directory as share\n"
        "path = share('gazebo_ros')\n"
        "ignored = other('gazebo_ros')\n"
        "named = share(package_name='gazebo_ros')\n"
    )
    (launch / "sample.launch.py").write_text(launch_source, encoding="utf-8")
    (folder / "nav2_params.yaml").write_text(
        "robot:\n  bt_navigator:\n    ros__parameters:\n      error_code_names: [planner]\n"
        "other:\n  ros__parameters:\n    error_code_names: [fixture]\n",
        encoding="utf-8",
    )
    plan = plan_migration(tmp_path, "humble", "jazzy")
    assert not plan.issues and not plan.diffs
    assert [(item.rule_id, item.line, item.disposition) for item in plan.findings] == [
        ("HJ-GAZEBO-LAUNCH", 2, "manual"),
        ("HJ-GAZEBO-LAUNCH", 4, "manual"),
        ("HJ-NAV2-BT-ERROR-CODES", 4, "manual"),
    ]


def test_unverified_migration_range_is_explicit(tmp_path: Path) -> None:
    assert SUPPORTED_PAIRS == (("humble", "jazzy"), ("jazzy", "lyrical"))
    with pytest.raises(ValueError, match="humble to jazzy"):
        plan_migration(tmp_path / "does-not-exist", "foxy", "lyrical")
