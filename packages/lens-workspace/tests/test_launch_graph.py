import shutil
from pathlib import Path

from lens_workspace import scan_workspace
from lens_workspace.launch_graph import LaunchParameter, extract_launch_graph

FIXTURE = Path(__file__).resolve().parents[3] / "fixtures/ws_launch_graph"
LAUNCH_PATH = "launch_graph_probe/launch/talker.launch.py"


def test_literal_launch_description_keeps_source_and_node_evidence() -> None:
    graph = extract_launch_graph(scan_workspace(FIXTURE))
    assert graph.issues == ()
    [node] = graph.nodes
    assert (node.path, node.line, node.col) == (LAUNCH_PATH, 9, 14)
    assert (node.package, node.executable, node.fqn) == (
        "demo_nodes_cpp",
        "talker",
        "/lab/stream",
    )
    assert node.remappings == (("chatter", "telemetry"),)
    assert node.parameters == (LaunchParameter("use_sim_time", "bool", True),)
    assert not node.conditional and not node.unresolved


def test_launch_substitutions_and_secret_values_are_not_assumed(tmp_path: Path) -> None:
    shutil.copytree(FIXTURE, tmp_path, dirs_exist_ok=True)
    source = tmp_path / LAUNCH_PATH
    source.write_text(
        source.read_text()
        .replace(
            "from launch import LaunchDescription",
            "from launch import LaunchDescription\nfrom launch.substitutions import LaunchConfiguration",
        )
        .replace(
            'namespace="/lab",',
            'namespace=LaunchConfiguration("ns"),\n        condition=condition,',
        )
        .replace(
            '"use_sim_time": True',
            '"use_sim_time": True, "api_token": 123456, "device": "value-in-source"',
        ),
        encoding="utf-8",
    )
    [node] = extract_launch_graph(scan_workspace(tmp_path)).nodes
    assert node.fqn is None and node.namespace is None and node.conditional
    assert node.unresolved == ("namespace",)
    assert node.parameters == (
        LaunchParameter("use_sim_time", "bool", True),
        LaunchParameter("api_token", "integer", None),
        LaunchParameter("device", "string", None),
    )


def test_discarded_action_is_not_an_expected_node_and_mutation_is_dynamic(
    tmp_path: Path,
) -> None:
    shutil.copytree(FIXTURE, tmp_path, dirs_exist_ok=True)
    source = tmp_path / LAUNCH_PATH
    original = source.read_text()
    source.write_text(original.replace("[talker]", "[]"), encoding="utf-8")
    assert extract_launch_graph(scan_workspace(tmp_path)).nodes == ()

    source.write_text(
        original.replace(
            "return LaunchDescription([talker])",
            "actions = []\n    actions.append(talker)\n    return LaunchDescription(actions)",
        ),
        encoding="utf-8",
    )
    graph = extract_launch_graph(scan_workspace(tmp_path))
    assert graph.nodes == () and len(graph.issues) == 1


def test_yaml_launch_preserves_tags_and_masks_string_values(tmp_path: Path) -> None:
    source = tmp_path / "talker.launch.yaml"
    source.write_text(
        """launch:
  - arg:
      name: mode
      default: local
  - node:
      pkg: demo_nodes_cpp
      exec: talker
      name: stream
      namespace: /lab
      remap:
        - from: chatter
          to: telemetry
      param:
        - name: use_sim_time
          value: true
        - name: rate
          value: 25.5
        - name: enabled_text
          value: "true"
""",
        encoding="utf-8",
    )
    graph = extract_launch_graph(scan_workspace(tmp_path))
    assert graph.issues == ()
    [node] = graph.nodes
    assert (node.path, node.line, node.col) == ("talker.launch.yaml", 5, 5)
    assert node.fqn == "/lab/stream" and not node.unresolved
    assert node.remappings == (("chatter", "telemetry"),)
    assert node.parameters == (
        LaunchParameter("use_sim_time", "bool", True),
        LaunchParameter("rate", "double", 25.5),
        LaunchParameter("enabled_text", "string", None),
    )


def test_yaml_launch_does_not_guess_from_aliases_or_duplicate_keys(
    tmp_path: Path,
) -> None:
    source = tmp_path / "talker.launch.yml"
    for content in (
        "launch:\n  - &saved {node: {pkg: demo, exec: fixture}}\n  - *saved\n",
        "launch:\n  - node:\n      name: first\n      name: second\n",
    ):
        source.write_text(content, encoding="utf-8")
        graph = extract_launch_graph(scan_workspace(tmp_path))
        assert graph.nodes == () and len(graph.issues) == 1


def test_literal_xml_launch_keeps_anchored_node_and_parameters(tmp_path: Path) -> None:
    source = tmp_path / "talker.launch.xml"
    source.write_text(
        """<launch>
  <arg name="mode" default="local"/>
  <node pkg="demo_nodes_cpp" exec="talker" name="stream" namespace="/lab">
    <remap from="chatter" to="telemetry"/>
    <param name="use_sim_time" value="true"/>
    <param name="period_ms" value="250" type="int"/>
    <param name="device" value="source-only" type="str"/>
    <param name="api_token" value="123456"/>
  </node>
</launch>
""",
        encoding="utf-8",
    )

    graph = extract_launch_graph(scan_workspace(tmp_path))
    assert graph.issues == ()
    [node] = graph.nodes
    assert (node.path, node.line, node.col) == ("talker.launch.xml", 3, 3)
    assert (node.package, node.executable, node.fqn) == (
        "demo_nodes_cpp",
        "talker",
        "/lab/stream",
    )
    assert node.remappings == (("chatter", "telemetry"),)
    assert node.parameters == (
        LaunchParameter("use_sim_time", "bool", True),
        LaunchParameter("period_ms", "integer", 250),
        LaunchParameter("device", "string", None),
        LaunchParameter("api_token", "integer", None),
    )
    assert not node.conditional and not node.unresolved


def test_xml_launch_keeps_dynamic_actions_and_entities_unresolved(
    tmp_path: Path,
) -> None:
    source = tmp_path / "talker.launch.xml"
    source.write_text(
        """<launch>
  <node pkg="demo_nodes_cpp" exec="talker" name="$(var name)" namespace="/lab" if="$(var enabled)">
    <remap from="chatter" to="$(var target)"/>
    <param from="$(find-pkg-share sample)/config.yaml"/>
  </node>
  <group><node pkg="demo_nodes_cpp" exec="talker" name="nested" namespace="/lab"/></group>
</launch>
""",
        encoding="utf-8",
    )
    graph = extract_launch_graph(scan_workspace(tmp_path))
    [issue] = graph.issues
    assert issue.path == "talker.launch.xml"
    [node] = graph.nodes
    assert node.name is None and node.fqn is None and node.conditional
    assert node.unresolved == ("name", "parameters", "remappings")

    source.write_text(
        '<!DOCTYPE launch [<!ENTITY sample "fixture">]><launch>&sample;</launch>',
        encoding="utf-8",
    )
    graph = extract_launch_graph(scan_workspace(tmp_path))
    assert graph.nodes == () and len(graph.issues) == 1
