from datetime import datetime, timezone
from pathlib import Path

import pytest
from lens_core.models import Endpoint, Node, QoS, Snapshot
from lens_workspace import compare_runtime, extract_code_graph, scan_workspace
from lens_workspace.authoring_scaffold import ScaffoldSpec, render_scaffold
from lens_workspace.launch_sources import resolve_launch_sources
from lens_workspace.runtime_diff import launch_topics

RECORDED_JOIN = (
    Path(__file__).resolve().parents[3] / "fixtures/ws_launch_graph/recorded_join"
)


def runtime_node(fqn: str, endpoints: list[tuple[str, str, QoS]] | None = None) -> Node:
    namespace, _, name = fqn.rpartition("/")
    return Node(
        fqn=fqn,
        name=name,
        namespace=namespace or "/",
        endpoints=[
            Endpoint(
                node_fqn=fqn,
                topic=topic,
                type=type_,
                kind="pub",
                gid=str(index),
                qos=qos,
            )
            for index, (topic, type_, qos) in enumerate(endpoints or [])
        ],
    )


def snapshot(nodes: list[Node]) -> Snapshot:
    return Snapshot(
        source_id="local",
        ts=datetime.now(timezone.utc),
        ros_distro="jazzy",
        rmw="rmw_fastrtps_cpp",
        domain_id=0,
        nodes=nodes,
    )


def test_join_matches_relative_names_and_reports_observed_endpoint_differences(
    tmp_path: Path,
) -> None:
    (tmp_path / "nodes.py").write_text(
        """from rclpy.node import Node
from std_msgs.msg import String
class Sensor(Node):
    def __init__(self):
        super().__init__("sensor")
        self.create_publisher(String, "state", QoSProfile(depth=10, reliability=ReliabilityPolicy.RELIABLE))
        self.create_publisher(String, "status", 10)
        self.create_publisher(String, "missing", 10)
        peer.create_publisher(String, "elsewhere", 10)
class Offline(Node):
    def __init__(self):
        super().__init__("planned")
""",
        encoding="utf-8",
    )
    result = compare_runtime(
        extract_code_graph(scan_workspace(tmp_path)),
        snapshot(
            [
                runtime_node(
                    "/fleet/sensor",
                    [
                        (
                            "/fleet/state",
                            "std_msgs/msg/String",
                            QoS(reliability="best_effort"),
                        ),
                        ("/fleet/status", "std_msgs/msg/Int64", QoS()),
                    ],
                ),
                runtime_node("/third_party"),
            ]
        ),
    )

    assert [
        (item.code.name, item.runtime_fqn, item.method, item.score)
        for item in result.matches
    ] == [
        ("sensor", "/fleet/sensor", "name", 1.0),
    ]
    assert [item.name for item in result.code_only] == ["planned"]
    assert result.runtime_only == ("/third_party",)
    assert [
        (item.field, item.expected, item.observed) for item in result.mismatches
    ] == [
        ("endpoint", "/fleet/missing", ()),
        ("qos.reliability", "reliable", ("best_effort",)),
        ("type", "std_msgs/msg/String", ("std_msgs/msg/Int64",)),
    ]


@pytest.mark.parametrize(
    ("filename", "source"),
    [
        (
            "sensors.py",
            "from rclpy.node import Node\n"
            'primary = Node("sensor", namespace="/fleet")\n'
            'secondary = Node("sensor")\n',
        ),
        (
            "sensors.cpp",
            'auto primary = std::make_shared<rclcpp::Node>("sensor", "/fleet");\n'
            'auto secondary = std::make_shared<rclcpp::Node>("sensor");\n',
        ),
    ],
)
def test_join_prefers_source_namespace_over_an_unqualified_name(
    tmp_path: Path, filename: str, source: str
) -> None:
    (tmp_path / filename).write_text(source, encoding="utf-8")

    result = compare_runtime(
        extract_code_graph(scan_workspace(tmp_path)),
        snapshot([runtime_node("/spare/sensor"), runtime_node("/fleet/sensor")]),
    )

    assert {
        (item.code.name, item.runtime_fqn, item.method, item.score)
        for item in result.matches
    } == {
        ("/fleet/sensor", "/fleet/sensor", "name", 1.0),
        ("sensor", "/spare/sensor", "name", 1.0),
    }
    assert not (result.code_only or result.runtime_only or result.ambiguities)


def test_join_resolves_unique_overlap_and_preserves_ambiguous_names(
    tmp_path: Path,
) -> None:
    (tmp_path / "sensors.cpp").write_text(
        """class Sensor : public rclcpp::Node {
public:
  Sensor() : rclcpp::Node("sensor") {
    this->create_publisher<std_msgs::msg::String>("/status", 10);
    create_publisher<std_msgs::msg::String>("/state", 10);
  }
};
auto duplicate = std::make_shared<rclcpp::Node>("duplicate");
""",
        encoding="utf-8",
    )
    result = compare_runtime(
        extract_code_graph(scan_workspace(tmp_path)),
        snapshot(
            [
                runtime_node(
                    "/renamed",
                    [
                        ("/status", "std_msgs/msg/String", QoS()),
                        ("/state", "std_msgs/msg/String", QoS()),
                        ("/extra", "std_msgs/msg/String", QoS()),
                    ],
                ),
                runtime_node("/one/duplicate"),
                runtime_node("/two/duplicate"),
            ]
        ),
    )

    (match,) = result.matches
    assert match.method == "topic_overlap" and match.score == 2 / 3
    assert [
        (item.field, item.expected, item.observed) for item in result.mismatches
    ] == [
        ("name", "sensor", ("renamed",)),
    ]
    (ambiguous,) = result.ambiguities
    assert ambiguous.code.name == "duplicate"
    assert ambiguous.runtime_fqns == ("/one/duplicate", "/two/duplicate")
    assert [item.name for item in result.code_only] == ["duplicate"]
    assert result.runtime_only == ("/one/duplicate", "/two/duplicate")


def test_join_keeps_direct_python_node_endpoint_owners_separate(tmp_path: Path) -> None:
    (tmp_path / "nodes.py").write_text(
        """import rclpy
from rclpy.node import Node as RosNode
from std_msgs.msg import String

def main():
    primary = RosNode("primary")
    standby = rclpy.create_node("standby")
    primary.create_publisher(String, "state", 10)
    alias = primary
    primary.create_publisher(String, "uncertain", 10)
    standby.create_publisher(String, "state", 8)
""",
        encoding="utf-8",
    )
    result = compare_runtime(
        extract_code_graph(scan_workspace(tmp_path)),
        snapshot(
            [
                runtime_node(
                    "/fleet/primary",
                    [
                        (
                            "/fleet/state",
                            "std_msgs/msg/String",
                            QoS(history="keep_last", depth=7),
                        )
                    ],
                ),
                runtime_node(
                    "/fleet/standby",
                    [
                        (
                            "/fleet/state",
                            "std_msgs/msg/String",
                            QoS(history="keep_last", depth=8),
                        )
                    ],
                ),
            ]
        ),
    )

    assert {match.runtime_fqn for match in result.matches} == {
        "/fleet/primary",
        "/fleet/standby",
    }
    (mismatch,) = result.mismatches
    assert (
        mismatch.runtime_fqn,
        mismatch.file,
        mismatch.line,
        mismatch.topic,
        mismatch.field,
        mismatch.expected,
        mismatch.observed,
    ) == ("/fleet/primary", "nodes.py", 8, "/fleet/state", "qos.depth", 10, (7,))


def create_launch_join_fixture(root: Path) -> None:
    files = render_scaffold(
        ScaffoldSpec("node_py", "launch_join_probe", node_name="default_stream")
    )
    files.pop("src/launch_join_probe/launch/default_stream.launch.py")
    setup = "src/launch_join_probe/setup.py"
    files[setup] = files[setup].replace(
        b"default_stream.launch.py", b"stream.launch.xml"
    )
    files["src/launch_join_probe/launch/stream.launch.xml"] = b"""<launch>
  <node pkg="launch_join_probe" exec="default_stream" name="stream" namespace="/lab">
    <remap from="~/status" to="telemetry"/>
  </node>
</launch>
"""
    for relative, content in files.items():
        path = root / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content)


@pytest.mark.parametrize("capture", ["fast-dds.json", "cyclone-dds.json"])
def test_join_resolves_launch_name_and_remapped_publisher(
    tmp_path: Path, capture: str
) -> None:
    create_launch_join_fixture(tmp_path)
    workspace = scan_workspace(tmp_path)
    graph = extract_code_graph(workspace)
    runtime = Snapshot.model_validate_json((RECORDED_JOIN / capture).read_bytes())
    assert compare_runtime(graph, runtime).runtime_only == ("/lab/stream",)

    bindings = resolve_launch_sources(workspace)
    (topic,) = launch_topics(graph, bindings)
    assert (topic.node_name, topic.runtime_fqn, topic.topic, topic.message_type) == (
        "default_stream",
        "/lab/stream",
        "/lab/telemetry",
        "std_msgs/msg/String",
    )
    (match,) = compare_runtime(graph, runtime, launch_sources=bindings).matches
    assert (match.code.name, match.runtime_fqn, match.method, match.score) == (
        "default_stream",
        "/lab/stream",
        "launch",
        0.9,
    )
    result = compare_runtime(graph, runtime, launch_sources=bindings)
    assert not result.mismatches and not result.runtime_only and not result.code_only

    publisher = next(
        item for item in runtime.nodes[0].endpoints if item.topic == "/lab/telemetry"
    )
    publisher.qos = QoS(history="keep_last", depth=7)
    (mismatch,) = compare_runtime(graph, runtime, launch_sources=bindings).mismatches
    assert (mismatch.field, mismatch.topic, mismatch.expected, mismatch.observed) == (
        "qos.depth",
        "/lab/telemetry",
        10,
        (7,),
    )

    launch = tmp_path / "src/launch_join_probe/launch/stream.launch.xml"
    launch.with_name("other.launch.xml").write_bytes(launch.read_bytes())
    assert resolve_launch_sources(scan_workspace(tmp_path)) == ()


def create_cmake_launch_join_fixture(root: Path) -> None:
    package = root / "src/cmake_join_probe"
    (package / "src").mkdir(parents=True, exist_ok=True)
    (package / "launch").mkdir(exist_ok=True)
    (package / "package.xml").write_text(
        """<package format="3">
  <name>cmake_join_probe</name><version>0.1.0</version>
  <description>CMake launch join fixture</description>
  <maintainer email="fixture@example.invalid">Fixture</maintainer><license>UNLICENSED</license>
  <buildtool_depend>ament_cmake</buildtool_depend>
  <depend>rclcpp</depend><depend>std_msgs</depend>
  <exec_depend>launch</exec_depend><exec_depend>launch_ros</exec_depend>
  <export><build_type>ament_cmake</build_type></export>
</package>
""",
        encoding="utf-8",
    )
    (package / "CMakeLists.txt").write_text(
        """cmake_minimum_required(VERSION 3.8)
project(cmake_join_probe)
find_package(ament_cmake REQUIRED)
find_package(rclcpp REQUIRED)
find_package(std_msgs REQUIRED)
add_executable(sensor_reader src/driver.cpp)
ament_target_dependencies(sensor_reader rclcpp std_msgs)
install(TARGETS sensor_reader DESTINATION lib/${PROJECT_NAME})
install(DIRECTORY launch DESTINATION share/${PROJECT_NAME})
ament_package()
""",
        encoding="utf-8",
    )
    (package / "src/driver.cpp").write_text(
        """#include <memory>
#include "rclcpp/rclcpp.hpp"
#include "std_msgs/msg/string.hpp"

class Driver : public rclcpp::Node {
 public:
  Driver() : rclcpp::Node("default_stream") {
    publisher_ = create_publisher<std_msgs::msg::String>("~/status", 10);
  }
 private:
  rclcpp::Publisher<std_msgs::msg::String>::SharedPtr publisher_;
};

int main(int argc, char **argv) {
  rclcpp::init(argc, argv);
  rclcpp::spin(std::make_shared<Driver>());
  rclcpp::shutdown();
  return 0;
}
""",
        encoding="utf-8",
    )
    (package / "launch/stream.launch.yaml").write_text(
        """launch:
  - node:
      pkg: cmake_join_probe
      exec: sensor_reader
      name: stream
      namespace: /lab
      remap:
        - from: ~/status
          to: telemetry
""",
        encoding="utf-8",
    )


@pytest.mark.parametrize("capture", ["cmake-fast-dds.json", "cmake-cyclone-dds.json"])
def test_join_resolves_literal_installed_cmake_executable(
    tmp_path: Path, capture: str
) -> None:
    create_cmake_launch_join_fixture(tmp_path)
    workspace = scan_workspace(tmp_path)
    bindings = resolve_launch_sources(workspace)
    graph = extract_code_graph(workspace)
    (topic,) = launch_topics(graph, bindings)
    assert (topic.file, topic.line, topic.topic) == (
        "src/cmake_join_probe/src/driver.cpp",
        8,
        "/lab/telemetry",
    )
    runtime = Snapshot.model_validate_json((RECORDED_JOIN / capture).read_bytes())
    result = compare_runtime(graph, runtime, launch_sources=bindings)
    (match,) = result.matches
    assert (match.method, match.code.file, match.runtime_fqn) == (
        "launch",
        "src/cmake_join_probe/src/driver.cpp",
        "/lab/stream",
    )
    assert not result.mismatches

    cmake = tmp_path / "src/cmake_join_probe/CMakeLists.txt"
    cmake.write_text(
        cmake.read_text().replace(
            "ament_package()", "include(extra.cmake)\nament_package()"
        )
    )
    assert resolve_launch_sources(scan_workspace(tmp_path)) == ()
