import json
import statistics
import sys
import time
from contextlib import ExitStack
from types import SimpleNamespace
from unittest.mock import patch

import rclpy
from lens_agent import snapshot
from lens_agent.observer import ObserverNode
from lens_agent.snapshot import capture_graph as current
from rclpy.context import Context
from rclpy.node import Node
from rclpy.qos import QoSProfile, ReliabilityPolicy, qos_profile_sensor_data
from std_msgs.msg import String

if sys.argv[1:] == ["--compare-native"]:

    def baseline(observer, source_id):
        # Disable the direct path without changing rclpy's installed public methods.
        with patch.object(snapshot, "rclpy_implementation", SimpleNamespace()):
            return current(observer, source_id)

else:
    from baseline import capture_graph as baseline


def measure(capture, observer):
    start = time.process_time()
    for _ in range(30):
        capture(observer, "cache-cpu-compare")
    return (time.process_time() - start) * 1000 / 30


context = Context()
rclpy.init(args=[], context=context)
with ExitStack() as stack:
    stack.callback(context.try_shutdown)
    observer = ObserverNode(context)
    stack.callback(observer.destroy_node)
    for idx in range(8):
        node = Node(
            f"fixture{idx}",
            context=context,
            enable_rosout=False,
            start_parameter_services=False,
        )
        stack.callback(node.destroy_node)
        for number in range(12):
            node.create_publisher(
                String,
                f"/publisher_{idx}/topic_{number}",
                QoSProfile(
                    depth=5 + number % 3,
                    reliability=ReliabilityPolicy.RELIABLE
                    if number % 2
                    else ReliabilityPolicy.BEST_EFFORT,
                ),
            )
            node.create_subscription(
                String,
                f"/publisher_{(idx + 1) % 8}/topic_{number}",
                lambda _message: None,
                qos_profile_sensor_data,
            )
            observer.create_subscription(
                String,
                f"/publisher_{idx}/topic_{number}",
                lambda _message: None,
                qos_profile_sensor_data,
            )
    time.sleep(0.5)
    left = baseline(observer, "cache-cpu-compare")
    right = current(observer, "cache-cpu-compare")
    assert (
        sum(
            endpoint.topic.startswith("/publisher_")
            for node in left.nodes
            for endpoint in node.endpoints
        )
        == 192
    )
    assert left.model_dump(exclude={"ts"}) == right.model_dump(exclude={"ts"})
    before, after = [], []
    for idx in range(6):
        if idx % 2:
            after.append(measure(current, observer))
            before.append(measure(baseline, observer))
        else:
            before.append(measure(baseline, observer))
            after.append(measure(current, observer))
    print(
        json.dumps(
            {
                "runs_per_version": len(before),
                "snapshots_per_run": 30,
                "nodes": len(left.nodes),
                "topics": len(left.topics),
                "visible_endpoints": sum(len(node.endpoints) for node in left.nodes),
                "own_topic_subscriptions": 96,
                "equivalent_snapshots_excluding_capture_time": True,
                "baseline_cpu_ms_per_snapshot": before,
                "current_cpu_ms_per_snapshot": after,
                "baseline_median": statistics.median(before),
                "current_median": statistics.median(after),
            },
            indent=2,
        )
    )
