from pathlib import Path

from lens_workspace import extract_code_graph, scan_workspace


def test_python_entities_link_to_source_and_resolve_static_names(
    tmp_path: Path,
) -> None:
    (tmp_path / "node.py").write_text(
        """from rclpy.node import Node
from std_msgs.msg import String as Sample

TOPIC = "/heartbeat"

class Reader(Node):
    SENSOR = "scan"

    def __init__(self):
        super().__init__("reader")
        self.create_publisher(Sample, TOPIC, 10)
        self.create_subscription(Sample, f"/{self.SENSOR}", self.on_scan,
                                 qos_profile_sensor_data, callback_group=self.callbacks)
        self.create_publisher(Sample, choose_topic(), QoSProfile(depth=3,
                              reliability=ReliabilityPolicy.BEST_EFFORT))
        self.create_service(Reset, srv_name="reset", callback=self.reset)
        self.create_timer(0.5, self.tick)
""",
        encoding="utf-8",
    )

    graph = extract_code_graph(scan_workspace(tmp_path))

    assert graph.issues == ()
    by_kind = {(item.kind, item.resolved_name): item for item in graph.entities}
    assert by_kind[("node_class", "Reader")].line == 6
    assert by_kind[("node", "reader")].enclosing == "Reader.__init__"
    publisher = by_kind[("publisher", "/heartbeat")]
    assert (publisher.file, publisher.line, publisher.col) == ("node.py", 11, 9)
    assert publisher.msg_type == "std_msgs/msg/String"
    assert publisher.qos is not None and publisher.qos.depth == 10
    subscriber = by_kind[("subscriber", "/scan")]
    assert subscriber.callback_group == "self.callbacks"
    assert subscriber.qos is not None and subscriber.qos.reliability == "best_effort"
    dynamic = by_kind[("publisher", None)]
    assert dynamic.dynamic and dynamic.name_expr == "choose_topic()"
    assert dynamic.qos is not None and dynamic.qos.reliability == "best_effort"
    assert by_kind[("service", "reset")].line == 16
    assert by_kind[("timer", "0.5")].line == 17


def test_python_ambiguous_constant_is_left_dynamic(tmp_path: Path) -> None:
    (tmp_path / "node.py").write_text(
        """TOPIC = "/global"

def add_publisher(node, TOPIC):
    return node.create_publisher(String, TOPIC, 10)
""",
        encoding="utf-8",
    )

    (item,) = extract_code_graph(scan_workspace(tmp_path)).entities

    assert item.dynamic and item.name_expr == "TOPIC"
    assert item.resolved_name is None


def test_cpp_templates_qos_and_initializers(tmp_path: Path) -> None:
    (tmp_path / "node.cpp").write_text(
        """#include <rclcpp/rclcpp.hpp>
constexpr auto kTopic = "/scan";

class Reader : public rclcpp::Node {
public:
  Reader() : rclcpp::Node("reader") {
    this->create_publisher<std_msgs::msg::String>(kTopic, rclcpp::QoS(10).best_effort());
    create_subscription<std_msgs::msg::String>("data", rclcpp::SensorDataQoS(), [] (auto) {});
  }
};
auto node = std::make_shared<rclcpp::Node>("helper");
""",
        encoding="utf-8",
    )

    graph = extract_code_graph(scan_workspace(tmp_path))

    assert graph.issues == ()
    by_kind = {(item.kind, item.resolved_name): item for item in graph.entities}
    assert by_kind[("node_class", "Reader")].line == 4
    assert by_kind[("node", "reader")].enclosing == "Reader.Reader"
    assert by_kind[("node", "helper")].line == 11
    publisher = by_kind[("publisher", "/scan")]
    assert publisher.msg_type == "std_msgs/msg/String"
    assert publisher.qos is not None and publisher.qos.depth == 10
    assert publisher.qos.reliability == "best_effort"
    subscriber = by_kind[("subscriber", "data")]
    assert subscriber.qos is not None and subscriber.qos.durability == "volatile"


def test_cpp_ros_node_class_factories_link_anchors_and_endpoints(
    tmp_path: Path,
) -> None:
    (tmp_path / "factory.cpp").write_text(
        """void bind(const char * configured_name) {
  const auto local = ::rclcpp::Node::make_shared("direct");
  local->create_publisher<std_msgs::msg::String>("status", 10);
  const auto managed = rclcpp_lifecycle::LifecycleNode::make_shared("managed", "/fleet");
  const auto external = other::Node::make_shared("external");
  const auto dynamic = rclcpp::Node::make_shared(configured_name);
}
""",
        encoding="utf-8",
    )

    graph = extract_code_graph(scan_workspace(tmp_path))
    assert graph.issues == ()
    assert [
        (item.resolved_name, item.line, item.dynamic)
        for item in graph.entities
        if item.kind == "node"
    ] == [
        ("direct", 2, False),
        ("/fleet/managed", 4, False),
        (None, 6, True),
    ]
    owner_by_line = {item.line: item.scope for item in graph.owners}
    assert owner_by_line[2] == owner_by_line[3]


def test_cpp_name_with_escape_stays_dynamic(tmp_path: Path) -> None:
    (tmp_path / "node.cpp").write_text(
        r'auto pub = node.create_publisher<Msgs>("/\x0061bc", 10);', encoding="utf-8"
    )

    (item,) = extract_code_graph(scan_workspace(tmp_path)).entities

    assert item.kind == "publisher" and item.dynamic
    assert item.resolved_name is None


def test_cpp_unqualified_node_initializers_require_a_known_direct_base(
    tmp_path: Path,
) -> None:
    (tmp_path / "constructors.cpp").write_text(
        """struct Reader : public rclcpp::Node {
  Reader() : Node("reader") {}
};
class Managed : public ::rclcpp_lifecycle::LifecycleNode {
public:
  Managed() : LifecycleNode("managed") {}
};
namespace local {
struct Node { explicit Node(const char *); };
}
struct LocalReader : public local::Node {
  LocalReader() : Node("local") {}
};
struct MemberShadow : public rclcpp::Node {
  MemberShadow() : rclcpp::Node("qualified"), Node("member") {}
  local::Node Node;
};
namespace derived {
struct Node : public rclcpp::Node {
  Node() : Node("delegated") {}
  explicit Node(const char *) : rclcpp::Node("actual") {}
};
}
""",
        encoding="utf-8",
    )
    graph = extract_code_graph(scan_workspace(tmp_path))

    assert graph.issues == ()
    assert [
        (item.resolved_name, item.enclosing, item.line)
        for item in graph.entities
        if item.kind == "node"
    ] == [
        ("reader", "Reader.Reader", 2),
        ("managed", "Managed.Managed", 6),
        ("qualified", "MemberShadow.MemberShadow", 15),
        ("actual", "derived.Node.Node", 21),
    ]


def test_graph_reports_parse_error_and_skips_symlink_swap(tmp_path: Path) -> None:
    original = tmp_path / "node.py"
    original.write_text(
        "node.create_publisher(String, '/ok', 10)\n\ndef bad(\n", encoding="utf-8"
    )
    scan = scan_workspace(tmp_path)

    graph = extract_code_graph(scan)
    assert [(item.kind, item.resolved_name) for item in graph.entities] == [
        ("publisher", "/ok")
    ]
    assert [issue.code for issue in graph.issues] == ["partial_parse"]

    original.unlink()
    target = tmp_path / "unscanned.txt"
    target.write_text(
        "node.create_publisher(String, '/unscanned', 10)", encoding="utf-8"
    )
    original.symlink_to(target)
    graph = extract_code_graph(scan)
    assert graph.entities == ()
    assert [issue.code for issue in graph.issues] == ["read_error"]
