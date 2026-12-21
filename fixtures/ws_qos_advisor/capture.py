"""Record endpoint evidence from the ROS graph and verify actual message delivery."""

import argparse
import json
import os
import time
from datetime import datetime, timezone

import rclpy
from rclpy.node import Node
from rclpy.qos import DurabilityPolicy, HistoryPolicy, QoSProfile, ReliabilityPolicy
from rclpy.topic_endpoint_info import TopicEndpointInfo
from reader import Reader
from std_msgs.msg import String

TOPIC = "/lab/state"


def runtime_node(node: Node, info: TopicEndpointInfo, kind: str) -> dict[str, object]:
    profile = info.qos_profile
    return {
        "fqn": node.get_fully_qualified_name(),
        "name": node.get_name(),
        "namespace": node.get_namespace(),
        "endpoints": [
            {
                "node_fqn": node.get_fully_qualified_name(),
                "topic": TOPIC,
                "type": info.topic_type,
                "kind": kind,
                "gid": bytes(info.endpoint_gid).hex(),
                "qos": {
                    "history": profile.history.name.casefold(),
                    "depth": profile.depth,
                    "reliability": profile.reliability.name.casefold(),
                    "durability": profile.durability.name.casefold(),
                },
            }
        ],
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("expected", choices=("reliable", "best_effort"))
    args = parser.parse_args()
    rclpy.init()
    try:
        reader = Reader()
        writer = rclpy.create_node("writer")
        publisher = writer.create_publisher(
            String,
            TOPIC,
            QoSProfile(
                depth=16,
                reliability=ReliabilityPolicy.BEST_EFFORT,
                durability=DurabilityPolicy.TRANSIENT_LOCAL,
                history=HistoryPolicy.KEEP_LAST,
            ),
        )
        try:
            deadline = time.monotonic() + 8
            while time.monotonic() < deadline:
                subscribers = writer.get_subscriptions_info_by_topic(TOPIC)
                publishers = reader.get_publishers_info_by_topic(TOPIC)
                if len(subscribers) == len(publishers) == 1:
                    break
                rclpy.spin_once(reader, timeout_sec=0.05)
            else:
                raise AssertionError(
                    "The ROS graph did not expose both fixture endpoints"
                )
            for _ in range(30):
                publisher.publish(String(data="state sample"))
                rclpy.spin_once(reader, timeout_sec=0.05)
                if reader.received:
                    break
            profile = subscribers[0].qos_profile
            assert profile.reliability.name.casefold() == args.expected
            assert profile.durability == DurabilityPolicy.TRANSIENT_LOCAL
            assert bool(reader.received) == (args.expected == "best_effort")
            if reader.received:
                assert reader.received == ["state sample"]
            print(
                json.dumps(
                    {
                        "source_id": "qos-advisor-fixture",
                        "ts": datetime.now(timezone.utc).isoformat(),
                        "ros_distro": os.environ["ROS_DISTRO"],
                        "rmw": os.environ["RMW_IMPLEMENTATION"],
                        "domain_id": 0,
                        "nodes": [
                            runtime_node(writer, publishers[0], "pub"),
                            runtime_node(reader, subscribers[0], "sub"),
                        ],
                    }
                )
            )
        finally:
            writer.destroy_node()
            reader.destroy_node()
    finally:
        rclpy.try_shutdown()


if __name__ == "__main__":
    main()
