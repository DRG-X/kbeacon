from pathlib import Path

import pytest
from lens_workspace import diagnose_workspace, scan_workspace

_MANIFEST = """<package format="3">
  <name>probe</name>
  <version>0.1.0</version>
  <description>Dependency evidence fixture</description>
  <maintainer email="fixture@example.invalid">Fixture</maintainer>
  <license>UNLICENSED</license>
  <exec_depend>rclpy</exec_depend>
  <exec_depend>std_msgs</exec_depend>
  <exec_depend>sensor_msgs</exec_depend>
  <export><build_type>ament_python</build_type></export>
</package>
"""


def _workspace(root: Path) -> Path:
    (root / "probe").mkdir()
    (root / "package.xml").write_text(_MANIFEST, encoding="utf-8")
    (root / "setup.py").write_text(
        "from setuptools import setup\n"
        "setup(name='probe', packages=['probe'], "
        "entry_points={'console_scripts': ['probe = probe.node:main']})\n",
        encoding="utf-8",
    )
    source = root / "probe" / "node.py"
    source.write_text(
        "from rclpy.node import Node\nfrom std_msgs.msg import String\n"
        "\ndef main():\n    return Node('probe').create_publisher(String, 'status', 10)\n",
        encoding="utf-8",
    )
    return source


def test_reports_unused_interface_dependency_at_manifest_tag(tmp_path: Path) -> None:
    _workspace(tmp_path)
    result = diagnose_workspace(scan_workspace(tmp_path))

    assert not result.issues
    assert len(result.diagnostics) == 1
    finding = result.diagnostics[0]
    assert (finding.code, finding.severity) == ("DEP-002", "info")
    assert (finding.path, finding.line, finding.col) == ("package.xml", 9, 3)
    assert "sensor_msgs" in finding.detail
    assert not finding.repair
    assert (tmp_path / "package.xml").read_text(encoding="utf-8") == _MANIFEST


@pytest.mark.parametrize(
    "change",
    [
        "import",
        "type_string",
        "dynamic_import",
        "invalid_source",
        "config",
        "condition",
        "export",
    ],
)
def test_leaves_uncertain_or_used_dependencies_alone(
    tmp_path: Path, change: str
) -> None:
    source = _workspace(tmp_path)
    source_additions = {
        "import": "from sensor_msgs.msg import Imu\n",
        "type_string": "MESSAGE_TYPE = 'sensor_msgs/msg/Imu'\n",
        "dynamic_import": "from importlib import import_module\n",
        "invalid_source": "def missing_colon()\n",
    }
    if change in source_additions:
        with source.open("a", encoding="utf-8") as writer:
            writer.write(source_additions[change])
    elif change == "config":
        (tmp_path / "driver.yaml").write_text("mode: sensor\n", encoding="utf-8")
    elif change == "export":
        (tmp_path / "package.xml").write_text(
            _MANIFEST.replace("</export>", '<loader plugin="plugins.xml"/></export>'),
            encoding="utf-8",
        )
    else:
        (tmp_path / "package.xml").write_text(
            _MANIFEST.replace(
                "<exec_depend>sensor_msgs",
                "<exec_depend condition=\"$ROS_DISTRO == 'jazzy'\">sensor_msgs",
            ),
            encoding="utf-8",
        )

    result = diagnose_workspace(scan_workspace(tmp_path))
    assert all(finding.code != "DEP-002" for finding in result.diagnostics)


@pytest.mark.parametrize(
    ("source", "extra_build", "reports"),
    [
        ("int main() { return 0; }", "", True),
        ('const char *type = "sensor_msgs/msg/Imu";', "", False),
        ("#include <sensor_msgs/msg/imu.hpp>", "", False),
        ('#define HEADER "generated.hpp"\n#include HEADER', "", False),
        ("void *load() { return dlopen(nullptr, 0); }", "", False),
        ("int main() { return 0; }", "include(build_setup.cmake)\n", False),
        ("int main() { return 0; }", "find_package(sensor_msgs REQUIRED)\n", False),
    ],
)
def test_cpp_executable_unused_interface_dependency(
    tmp_path: Path, source: str, extra_build: str, reports: bool
) -> None:
    manifest = (
        _MANIFEST.replace("ament_python", "ament_cmake")
        .replace(
            "<exec_depend>rclpy</exec_depend>",
            "<buildtool_depend>ament_cmake</buildtool_depend>",
        )
        .replace(
            "<exec_depend>std_msgs</exec_depend>",
            "<depend>std_msgs</depend>",
        )
    )
    (tmp_path / "package.xml").write_text(manifest, encoding="utf-8")
    (tmp_path / "CMakeLists.txt").write_text(
        "cmake_minimum_required(VERSION 3.22)\n"
        "project(probe)\n"
        "find_package(ament_cmake REQUIRED)\n"
        + extra_build
        + "add_executable(probe main.cpp)\n"
        "install(TARGETS probe DESTINATION lib/${PROJECT_NAME})\n"
        "ament_package()\n",
        encoding="utf-8",
    )
    (tmp_path / "main.cpp").write_text(source + "\n", encoding="utf-8")

    result = diagnose_workspace(scan_workspace(tmp_path))
    findings = [item for item in result.diagnostics if item.code == "DEP-002"]
    assert bool(findings) is reports
    if reports:
        [item] = findings
        assert (item.path, item.line) == ("package.xml", 9)
        assert not item.repair
