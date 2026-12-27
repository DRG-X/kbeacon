"""Verify a backward /clock sample in a disposable ROS graph."""

import signal
import subprocess
import sys
import time
from datetime import datetime, timezone
from struct import pack
from types import SimpleNamespace

import rclpy
from lens_agent.metrics import TopicMeasurements
from lens_agent.observer import ObserverNode
from lens_agent.observer_executor import ObserverExecutor
from lens_agent.readers import ClockReader
from lens_agent.sample_pump import PumpCallbacks
from lens_agent.sampling import TopicSampler, TopicSelection, _SubscriptionState
from lens_core.models import CLOCK_MESSAGE_TYPE
from lens_server.store import SnapshotStore
from rclpy.context import Context
from rclpy.node import Node
from rclpy.serialization import deserialize_message, serialize_message
from rosgraph_msgs.msg import Clock
from std_msgs.msg import String
from verify_node_exit import wait_for


def verify_clock_serialization() -> None:
    source = Clock()
    source.clock.sec, source.clock.nanosec = -3, 123_456_789
    data = serialize_message(source)
    decoded = deserialize_message(data, Clock)
    expected = decoded.clock.sec * 1_000_000_000 + decoded.clock.nanosec
    reader = ClockReader()
    if not reader.receive_serialized(data):
        reader.receive(decoded, 0)
    assert reader._sim_ns == expected

    for header, layout in ((b"\0\0\0\0", ">iI"), (b"\0\1\0\0", "<iI")):
        assert reader.receive_serialized(header + pack(layout, -3, 123_456_789))
        assert reader._sim_ns == expected
    assert not reader.receive_serialized(b"\0\7\0\0" + data[4:])
    assert not reader.receive_serialized(data[:8])
    assert reader._sim_ns == expected


def verify_clock_drain() -> None:
    reader = ClockReader()
    sampler = TopicSampler(
        SimpleNamespace(),
        {"/clock": reader.receive},
        reader.now_ns,
        clock_reader=reader.receive_serialized,
    )
    state = _SubscriptionState(
        CLOCK_MESSAGE_TYPE,
        TopicSelection("rate_only"),
        False,
        False,
        TopicMeasurements(0),
    )
    sampler.active["/clock"] = state

    def payload(seconds: int) -> bytes:
        return b"\0\1\0\0" + pack("<iI", seconds, 7)

    sampler._pumps["/clock"] = SimpleNamespace(
        subscription=SimpleNamespace(msg_type=Clock),
        drain=lambda: ((0.1, 12, payload(10)), (0.2, 12, payload(11))),
    )
    sampler.drain_pumps()
    assert reader._sim_ns == 11_000_000_007, reader._sim_ns
    assert not state.samples
    sampler._pumps["/clock"].drain = lambda: ((0.3, 1, b"x"),)
    sampler.drain_pumps()
    assert reader._sim_ns == 11_000_000_007, reader._sim_ns
    assert reader._backward_jump is None

    state.selection = TopicSelection("field_sample", ("clock.sec",))
    clock = Clock()
    clock.clock.sec, clock.clock.nanosec = 9, 7
    detailed = serialize_message(clock)
    sampler._pumps["/clock"].drain = lambda: ((0.4, len(detailed), detailed),)
    sampler.drain_pumps()
    [sample] = state.samples
    assert sample.value == {"clock.sec": 9}
    assert reader._backward_jump is not None
    assert reader._backward_jump.previous_ns == "11000000007"
    assert reader._backward_jump.current_ns == "9000000007"
    stats = state.measurements.stats(
        "/clock", "field_sample", seconds=1, now=0.5, stamp=datetime.now(timezone.utc)
    )
    assert stats.msg_count == 4


def verify_worker_fallback(node: Node) -> None:
    """A stopped pump must return its raw subscription before the next graph poll."""
    observer = ObserverNode(node.context)
    executor = ObserverExecutor(observer)
    group = PumpCallbacks()
    group.worker_active.set()
    topic = "/observer_worker_control"
    publisher = node.create_publisher(String, topic, 5)
    received = []
    try:
        sub = observer.create_subscription(
            String,
            topic,
            lambda raw: received.append(raw),
            5,
            callback_group=group,
            raw=True,
        )
        executor.refresh_subscriptions()
        assert sub.handle not in executor._handles
        group.worker_active.clear()
        deadline = time.monotonic() + 5
        while not received and time.monotonic() < deadline:
            publisher.publish(String(data="fallback"))
            executor.spin_once(timeout_sec=0.04)
        assert received and deserialize_message(received[0], String).data == "fallback"
        observer.destroy_subscription(sub)
        executor.refresh_subscriptions()
        assert sub.handle not in executor._handles
    finally:
        executor.shutdown()
        observer.destroy_node()
        node.destroy_publisher(publisher)


def verify_scan_priority() -> None:
    sampler = TopicSampler(SimpleNamespace(), {}, lambda topic: None)
    for topic, kind in (
        ("/front", "sensor_msgs/msg/LaserScan"),
        ("/imu", "sensor_msgs/msg/Imu"),
        ("/idle", "std_msgs/msg/String"),
    ):
        sampler.active[topic] = _SubscriptionState(
            kind, TopicSelection("rate_only"), False, False, TopicMeasurements(0)
        )
    sampler.demote({"/front": 500, "/imu": 100, "/idle": 0}, cpu_only=True)
    sampler.demote({"/front": 500, "/idle": 0}, cpu_only=True)
    assert sampler.demoted == {"/imu"}
    sampler.demote({"/front": 500})
    assert sampler.demoted == {"/imu", "/front"}


def main() -> None:
    rclpy.init()
    verify_scan_priority()
    verify_clock_serialization()
    verify_clock_drain()
    node = Node("fault_clock")
    verify_worker_fallback(node)
    publisher = node.create_publisher(Clock, "/clock", 10)
    shadow_context = Context()
    rclpy.init(context=shadow_context)
    shadow = Node("wrong_clock", context=shadow_context)
    store = SnapshotStore()

    def clock_types(snapshot):
        return next(
            (set(topic.types) for topic in snapshot.topics if topic.name == "/clock"),
            set(),
        )

    with subprocess.Popen(
        [sys.executable, "-m", "lens_agent.live", "--source-id", "clock-jump"],
        stdout=subprocess.PIPE,
        bufsize=0,
    ) as observer:
        try:
            wait_for(
                observer,
                store,
                lambda snap: (
                    bool(snap.clock.clock_present)
                    and publisher.get_subscription_count() > 0
                ),
            )

            def publish(seconds: int) -> None:
                reading = Clock()
                reading.clock.sec, reading.clock.nanosec = seconds, 7
                for _ in range(5):
                    publisher.publish(reading)
                    time.sleep(0.04)

            for seconds in (1_700_000_001, 1_700_000_002):
                publish(seconds)
                healthy = wait_for(observer, store, lambda _: True)
                assert healthy.clock.backward_jump is None
            publish(1_700_000_000)
            snapshot = wait_for(
                observer,
                store,
                lambda _: any(
                    item.rule_id == "TIME-003" for item in store.findings("clock-jump")
                ),
            )
            [finding] = [
                item
                for item in store.findings("clock-jump")
                if item.rule_id == "TIME-003"
            ]
            payload = finding.evidence[0].payload
            assert isinstance(payload, dict)
            assert payload["previous_ns"] == "1700000002000000007"
            assert payload["current_ns"] == "1700000000000000007"
            assert payload["delta_ns"] == "-2000000000"
            print(f"{snapshot.rmw}: saw a backward /clock jump of exactly 2 seconds")

            shadow.create_publisher(String, "/clock", 10)
            wait_for(
                observer,
                store,
                lambda snap: (
                    snap.clock.clock_present
                    and clock_types(snap) == {CLOCK_MESSAGE_TYPE, "std_msgs/msg/String"}
                ),
            )
            publish(1_699_999_999)
            wait_for(
                observer,
                store,
                lambda snap: (
                    snap.clock.backward_jump is not None
                    and snap.clock.backward_jump.current_ns == "1699999999000000007"
                ),
            )
            node.destroy_publisher(publisher)
            wait_for(
                observer,
                store,
                lambda snap: (
                    snap.clock.clock_present is False
                    and snap.clock.clock_publisher is None
                    and snap.clock.backward_jump is None
                    and clock_types(snap) == {"std_msgs/msg/String"}
                ),
            )
            publisher = node.create_publisher(Clock, "/clock", 10)
            wait_for(
                observer,
                store,
                lambda snap: (
                    snap.clock.clock_present and publisher.get_subscription_count() > 0
                ),
            )
            publish(1_699_999_998)
            wait_for(
                observer,
                store,
                lambda snap: (
                    snap.clock.backward_jump is None
                    and any(
                        topic.name == "/clock"
                        and topic.stats
                        and topic.stats.msg_count > 0
                        for topic in snap.topics
                    )
                ),
            )
            observer.send_signal(signal.SIGINT)
            assert observer.wait(timeout=5) == 0
            print(
                f"{snapshot.rmw}: correctly sampled typed /clock through a conflicting publisher and replacement"
            )
        finally:
            if observer.poll() is None:
                observer.kill()
                observer.wait(timeout=5)
            store.close()
            shadow.destroy_node()
            shadow_context.try_shutdown()
            node.destroy_node()
            rclpy.shutdown()


if __name__ == "__main__":
    main()
