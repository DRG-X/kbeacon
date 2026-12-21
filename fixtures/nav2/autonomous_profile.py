"""Configure the installed Nav2 defaults for autonomous headless navigation."""

from pathlib import Path
from xml.etree import ElementTree

_XACRO = "http://www.ros.org/wiki/xacro"

_TREES = (
    (
        "default_nav_to_pose_bt_xml",
        "navigate_to_pose_w_replanning_and_recovery.xml",
        "ComputePathToPose",
    ),
    (
        "default_nav_through_poses_bt_xml",
        "navigate_through_poses_w_replanning_and_recovery.xml",
        "ComputePathThroughPoses",
    ),
)


def configure_simulated_lidar(source: Path, output: Path, rate_hz: float) -> None:
    """Set the Gazebo scan period on a disposable copy of the installed model."""
    ElementTree.register_namespace("xacro", _XACRO)
    parser = ElementTree.XMLParser(target=ElementTree.TreeBuilder(insert_comments=True))
    tree = ElementTree.parse(source, parser)
    lidars = tree.findall(
        "./model/link/sensor[@name='hls_lfcd_lds'][@type='gpu_lidar']"
    )
    rates = lidars[0].findall("update_rate") if len(lidars) == 1 else []
    if len(rates) != 1:
        raise ValueError("Expected one TurtleBot3 GPU lidar with an update rate")
    rates[0].text = str(rate_hz)
    tree.write(output, encoding="utf-8", xml_declaration=True)


def _fix_selector(
    root: ElementTree.Element,
    pipeline: ElementTree.Element,
    *,
    role: str,
    plugin: str,
    consumer_tag: str,
) -> None:
    selected = f"selected_{role}"
    reference = "{" + selected + "}"
    matches = list(root.iter(f"{role.title()}Selector"))
    expected_ports = {
        selected: reference,
        f"default_{role}": plugin,
        "topic_name": f"{role}_selector",
    }
    if (
        len(matches) != 1
        or matches[0] not in pipeline
        or matches[0].attrib != expected_ports
    ):
        raise ValueError(f"Expected one default {role} selector for {plugin}")

    selector = matches[0]
    references = [
        (node, port, value)
        for node in root.iter()
        if node is not selector
        for port, value in node.attrib.items()
        if selected in value
    ]
    if len(references) != 1 or any(selected in text for text in root.itertext()):
        raise ValueError(f"Expected one independent use of the {role} selector")
    consumer, port, value = references[0]
    if (
        consumer.tag != consumer_tag
        or consumer not in pipeline.iter()
        or port != f"{role}_id"
        or value != reference
    ):
        raise ValueError(f"Unsupported {role} selector consumer")
    consumer.set(port, plugin)
    pipeline.remove(selector)


def _fixed_tree(source: Path, planner_tag: str) -> ElementTree.ElementTree:
    parser = ElementTree.XMLParser(target=ElementTree.TreeBuilder(insert_comments=True))
    try:
        tree = ElementTree.parse(source, parser)
        root = tree.getroot()
        pipelines = root.findall("./BehaviorTree[@ID='MainTree']//PipelineSequence")
        if (
            root.tag != "root"
            or root.get("BTCPP_format") != "4"
            or root.get("main_tree_to_execute") != "MainTree"
            or len(pipelines) != 1
            or pipelines[0].get("name") != "NavigateWithReplanning"
        ):
            raise ValueError("Expected the default navigation and recovery pipeline")
        pipeline = pipelines[0]
        _fix_selector(
            root,
            pipeline,
            role="controller",
            plugin="FollowPath",
            consumer_tag="FollowPath",
        )
        _fix_selector(
            root, pipeline, role="planner", plugin="GridBased", consumer_tag=planner_tag
        )
    except (ElementTree.ParseError, OSError, ValueError) as exc:
        raise ValueError(f"Could not configure {source.name}: {exc}") from exc
    return tree


def configure_autonomous_profile(
    params: dict, installed_trees: Path, output: Path
) -> None:
    """Keep stock navigation and recovery while omitting unused external inputs."""
    controller = params["controller_server"]["ros__parameters"]
    planner = params["planner_server"]["ros__parameters"]
    navigator = params["bt_navigator"]["ros__parameters"]
    behavior = params["behavior_server"]["ros__parameters"]
    docking = params["docking_server"]["ros__parameters"]
    dock_plugin = docking["simple_charging_dock"]
    if (
        controller.get("controller_plugins") != ["FollowPath"]
        or planner.get("planner_plugins") != ["GridBased"]
        or navigator.get("navigators") != ["navigate_to_pose", "navigate_through_poses"]
        or any(navigator.get(parameter) for parameter, _, _ in _TREES)
    ):
        raise ValueError(
            "Autonomous fixture needs the stock planners and default behavior trees"
        )
    if (
        "assisted_teleop" not in behavior["behavior_plugins"]
        or behavior["assisted_teleop"].get("plugin") != "nav2_behaviors::AssistedTeleop"
        or docking.get("dock_plugins") != ["simple_charging_dock"]
        or dock_plugin.get("plugin") != "opennav_docking::SimpleChargingDock"
    ):
        raise ValueError(
            "Autonomous fixture needs the stock teleoperation and charging-dock plugins"
        )

    trees = [
        (
            parameter,
            output / filename,
            _fixed_tree(installed_trees / filename, planner_tag),
        )
        for parameter, filename, planner_tag in _TREES
    ]
    for _, path, tree in trees:
        tree.write(path, encoding="utf-8", xml_declaration=True)

    behavior["behavior_plugins"].remove("assisted_teleop")
    dock_plugin["use_external_detection_pose"] = False
    for parameter, path, _ in trees:
        navigator[parameter] = str(path)
