"""Verify actual TF lookup errors and dynamic transform bandwidth evidence."""

import subprocess
import sys
from contextlib import ExitStack
from decimal import Decimal
from threading import Event, Thread

import rclpy
from geometry_msgs.msg import TransformStamped
from lens_core.models import Finding, Snapshot
from lens_core.rules import evaluate_snapshot
from lens_server.store import SnapshotStore
from live_rules import require_isolation
from rclpy.node import Node
from rclpy.time import Time
from std_msgs.msg import String
from tf2_msgs.msg import TFMessage
from tf2_ros import Buffer, ExtrapolationException
from verify import stop
from verify_node_exit import wait_for

SOURCE = "tf-evidence"
REFERENCE_TOPIC = "/fixture_reference_traffic"
PARENT = "fixture_world"
CHILD = "fixture_base"
PUBLISHED_STEP_S = 0.08


def transform(child: str, time: Time) -> TransformStamped:
    value = TransformStamped()
    value.header.stamp = time.to_msg()
    value.header.frame_id = PARENT
    value.child_frame_id = child
    value.transform.rotation.w = 1.0
    return value


def findings(snapshot: Snapshot, rule: str) -> list[Finding]:
    return [
        finding for finding in evaluate_snapshot(snapshot) if finding.rule_id == rule
    ]


def health_sample(snapshot: Snapshot) -> bool:
    stats = {topic.name: topic.stats for topic in snapshot.topics}
    observed, reference = stats.get("/tf"), stats.get(REFERENCE_TOPIC)
    return (
        observed is not None
        and reference is not None
        and observed.window_s == reference.window_s
        and (observed.hz_avg or 0) >= 8
        and (reference.hz_avg or 0) >= 8
        and 0 < observed.bw_bytes_s < reference.bw_bytes_s
    )


def exercise_lookups(node: Node) -> None:
    buffer = Buffer()
    available = Time(seconds=1_700_000_000)
    requested = Time(seconds=1_700_000_000, nanoseconds=5_000_000)
    buffer.set_transform(transform(CHILD, available), "fixture")
    result = buffer.lookup_transform(PARENT, CHILD, available)
    assert result.child_frame_id == CHILD
    assert result.header.stamp == available.to_msg()
    try:
        buffer.lookup_transform(PARENT, CHILD, requested)
    except ExtrapolationException as exc:
        node.get_logger().warning(str(exc))
    else:
        raise AssertionError("The future TF lookup unexpectedly succeeded")


def main() -> None:
    require_isolation()
    rclpy.init(args=[])
    with ExitStack() as resources:
        resources.callback(rclpy.try_shutdown)
        node = Node("fixture_tf_evidence")
        resources.callback(node.destroy_node)
        tf = node.create_publisher(TFMessage, "/tf", 10)
        reference = node.create_publisher(String, REFERENCE_TOPIC, 10)
        reference_payload = String(data="x" * 192)
        heavy = Event()
        halt = Event()

        def publish() -> None:
            while not halt.is_set():
                now = node.get_clock().now()
                frames = [transform(CHILD, now)]
                if heavy.is_set():
                    frames.extend(
                        transform(f"fixture_joint_{index}", now) for index in range(6)
                    )
                tf.publish(TFMessage(transforms=frames))
                reference.publish(reference_payload)
                halt.wait(PUBLISHED_STEP_S)

        producer = Thread(target=publish)
        producer.start()
        resources.callback(producer.join)
        resources.callback(halt.set)

        store = SnapshotStore()
        resources.callback(store.close)
        observer = resources.enter_context(
            subprocess.Popen(
                [sys.executable, "-m", "lens_agent.live", "--source-id", SOURCE],
                stdout=subprocess.PIPE,
                bufsize=0,
            )
        )
        resources.callback(stop, observer)
        healthy = wait_for(observer, store, health_sample)
        assert not findings(healthy, "TF-008")
        assert not findings(healthy, "TF-009")
        heavy.set()
        traffic = wait_for(
            observer, store, lambda snapshot: bool(findings(snapshot, "TF-009"))
        )
        [finding] = findings(traffic, "TF-009")
        assert finding.entities == ["/tf"]
        evidence = finding.evidence[0].payload
        assert isinstance(evidence, dict)
        assert isinstance(evidence["share"], float) and evidence["share"] > 0.5
        assert (
            isinstance(evidence["measured_hz"], float)
            and evidence["measured_hz"] < 1000
        )

        exercise_lookups(node)
        fault = wait_for(
            observer, store, lambda snapshot: bool(findings(snapshot, "TF-008"))
        )
        [finding] = findings(fault, "TF-008")
        assert finding.entities == ["/fixture_tf_evidence", CHILD, PARENT]
        log = finding.evidence[0].payload
        assert isinstance(log, dict)
        assert log["reason"] == "extrapolation_future"
        assert Decimal(str(log["requested_minus_available_ms"])) == Decimal("5")

        heavy.clear()
        recovered = wait_for(observer, store, health_sample)
        assert not findings(recovered, "TF-008")
        assert not findings(recovered, "TF-009")
        print(
            f"{recovered.ros_distro} {recovered.rmw}: sampled TF bandwidth share "
            f"{evidence['share']:.3f} at {evidence['measured_hz']:.1f} Hz, reported the "
            "real 5 ms TF2 extrapolation, and passed the healthy controls",
        )


if __name__ == "__main__":
    main()
