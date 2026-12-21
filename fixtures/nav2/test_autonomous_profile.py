from copy import deepcopy
from pathlib import Path
from xml.etree import ElementTree

import pytest
from autonomous_profile import configure_autonomous_profile, configure_simulated_lidar

_TREES = {
    "default_nav_to_pose_bt_xml": (
        "navigate_to_pose_w_replanning_and_recovery.xml",
        "ComputePathToPose",
    ),
    "default_nav_through_poses_bt_xml": (
        "navigate_through_poses_w_replanning_and_recovery.xml",
        "ComputePathThroughPoses",
    ),
}


@pytest.fixture()
def inputs(tmp_path):
    params = {
        "behavior_server": {
            "ros__parameters": {
                "behavior_plugins": ["spin", "assisted_teleop", "backup", "wait"],
                "assisted_teleop": {"plugin": "nav2_behaviors::AssistedTeleop"},
            }
        },
        "docking_server": {
            "ros__parameters": {
                "dock_plugins": ["simple_charging_dock"],
                "simple_charging_dock": {
                    "plugin": "opennav_docking::SimpleChargingDock",
                    "use_external_detection_pose": True,
                    "use_stall_detection": False,
                },
            }
        },
        "controller_server": {
            "ros__parameters": {"controller_plugins": ["FollowPath"]}
        },
        "planner_server": {"ros__parameters": {"planner_plugins": ["GridBased"]}},
        "bt_navigator": {
            "ros__parameters": {
                "navigators": ["navigate_to_pose", "navigate_through_poses"]
            }
        },
        "amcl": {"ros__parameters": {"transform_tolerance": 1.0}},
    }
    sources, output = tmp_path / "installed", tmp_path / "configured"
    sources.mkdir()
    output.mkdir()
    for name, planner_tag in _TREES.values():
        (sources / name).write_text(
            f"""<root BTCPP_format="4" main_tree_to_execute="MainTree">
  <BehaviorTree ID="MainTree">
    <RecoveryNode number_of_retries="6" name="NavigateRecovery">
      <PipelineSequence name="NavigateWithReplanning">
        <ControllerSelector selected_controller="{{selected_controller}}" default_controller="FollowPath" topic_name="controller_selector"/>
        <PlannerSelector selected_planner="{{selected_planner}}" default_planner="GridBased" topic_name="planner_selector"/>
        <RateController hz="1.0">
          <{planner_tag} goal="{{goal}}" path="{{path}}" planner_id="{{selected_planner}}"/>
        </RateController>
        <FollowPath path="{{path}}" controller_id="{{selected_controller}}"/>
      </PipelineSequence>
      <Sequence><Spin/><BackUp/><Wait/></Sequence>
    </RecoveryNode>
  </BehaviorTree>
</root>""",
            encoding="utf-8",
        )
    return params, sources, output


def test_profile_keeps_navigation_and_recovery_with_fixed_plugins(inputs):
    params, sources, output = inputs
    stock = deepcopy(params)
    original_sources = {path: path.read_bytes() for path in sources.iterdir()}

    configure_autonomous_profile(params, sources, output)

    expected = deepcopy(stock)
    expected["behavior_server"]["ros__parameters"]["behavior_plugins"].remove(
        "assisted_teleop"
    )
    expected["docking_server"]["ros__parameters"]["simple_charging_dock"][
        "use_external_detection_pose"
    ] = False
    for parameter, (name, planner_tag) in _TREES.items():
        generated = output / name
        expected["bt_navigator"]["ros__parameters"][parameter] = str(generated)
        tree = ElementTree.parse(generated)
        assert tree.find(".//ControllerSelector") is None
        assert tree.find(".//PlannerSelector") is None
        assert tree.find(".//FollowPath").attrib["controller_id"] == "FollowPath"
        assert tree.find(f".//{planner_tag}").attrib["planner_id"] == "GridBased"
        assert tree.find(".//RecoveryNode").attrib["number_of_retries"] == "6"
        assert [node.tag for node in tree.findall(".//Sequence/*")] == [
            "Spin",
            "BackUp",
            "Wait",
        ]
    assert params == expected
    assert {path: path.read_bytes() for path in sources.iterdir()} == original_sources


@pytest.mark.parametrize(
    "change", ["multiple plugins", "different selector", "extra use"]
)
def test_profile_rejects_ambiguous_stock_variants_before_writing(inputs, change):
    params, sources, output = inputs
    if change == "multiple plugins":
        params["controller_server"]["ros__parameters"]["controller_plugins"].append(
            "Other"
        )
    else:
        path = sources / _TREES["default_nav_through_poses_bt_xml"][0]
        contents = path.read_text(encoding="utf-8")
        if change == "different selector":
            contents = contents.replace(
                'topic_name="controller_selector"', 'topic_name="other"'
            )
        else:
            contents = contents.replace(
                "<Spin/>", '<Spin other="{selected_controller}"/>'
            )
        path.write_text(contents, encoding="utf-8")
    before = deepcopy(params)

    with pytest.raises(ValueError):
        configure_autonomous_profile(params, sources, output)

    assert params == before
    assert list(Path(output).iterdir()) == []


def test_simulated_lidar_changes_only_the_selected_scan_rate(tmp_path):
    source, output = tmp_path / "installed.xacro", tmp_path / "fixture.xacro"
    stock = """<sdf xmlns:xacro="http://www.ros.org/wiki/xacro">
      <xacro:arg name="namespace" default=""/>
      <model><link>
        <sensor name="hls_lfcd_lds" type="gpu_lidar">
          <update_rate>5</update_rate><topic>$(arg namespace)/scan</topic>
        </sensor>
        <sensor name="camera" type="depth"><update_rate>5</update_rate></sensor>
      </link></model>
    </sdf>"""
    source.write_text(stock, encoding="utf-8")
    configure_simulated_lidar(source, output, 20.0)
    assert source.read_text(encoding="utf-8") == stock
    configured = ElementTree.parse(output)
    assert configured.findtext(".//sensor[@name='hls_lfcd_lds']/update_rate") == "20.0"
    assert configured.findtext(".//sensor[@name='camera']/update_rate") == "5"
    assert configured.findtext(".//sensor[@name='hls_lfcd_lds']/topic") == (
        "$(arg namespace)/scan"
    )
    assert configured.getroot()[0].tag == "{http://www.ros.org/wiki/xacro}arg"
    assert "<xacro:arg" in output.read_text(encoding="utf-8")

    source.write_text(stock.replace("gpu_lidar", "ray"), encoding="utf-8")
    with pytest.raises(ValueError, match="Expected one TurtleBot3 GPU lidar"):
        configure_simulated_lidar(source, tmp_path / "rejected.xacro", 20.0)
    assert not (tmp_path / "rejected.xacro").exists()
