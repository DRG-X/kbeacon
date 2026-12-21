"""Toggle isolated synthetic DDS faults without publishing message data."""

import argparse
import json
import queue
import signal
import sys
import threading
import time

import rclpy
from live_rules import ignore, require_isolation
from rclpy.executors import ExternalShutdownException, SingleThreadedExecutor
from rclpy.node import Node
from rclpy.qos import QoSProfile, ReliabilityPolicy
from rclpy.signals import SignalHandlerOptions
from std_msgs.msg import Int32, String
from std_srvs.srv import Trigger

TOPIC = "/fixture_lifecycle_qos"
TYPE_TOPIC = "/fixture_lifecycle_types"
COMMAND_TOPIC = "/cmd_vel_nav"
MATCH_TOPIC = "/fixture_sensor_temperature"
TYPO_TOPIC = "/fixture_sensor_temperatuer"
RANGE_TOPIC = "/fixture_range_watch"
STATUS_TOPIC = "/fixture_status_indicator"
QUERY_SERVICE = "/fixture_application_query"
DUPLICATE_NAME = "fixture_lifecycle_duplicate"
PARAMETER_NODE = "fixture_parameter_pause"


def duplicate_node() -> Node:
    return Node(DUPLICATE_NAME, enable_rosout=False, start_parameter_services=False)


def answer_query(
    _request: Trigger.Request, response: Trigger.Response
) -> Trigger.Response:
    response.success = True
    return response


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--foreign", action="store_true")
    args = parser.parse_args()
    require_isolation()
    rclpy.init(args=[], signal_handler_options=SignalHandlerOptions.NO)
    shutdown = threading.Event()
    signal.signal(signal.SIGTERM, lambda *_: shutdown.set())
    source = Node(
        "fixture_lifecycle_foreign" if args.foreign else "fixture_lifecycle_source"
    )
    executor = SingleThreadedExecutor()
    executor.add_node(source)
    best_effort = QoSProfile(depth=5, reliability=ReliabilityPolicy.BEST_EFFORT)
    reliable = QoSProfile(depth=5, reliability=ReliabilityPolicy.RELIABLE)
    sink = None
    duplicate = None
    subscription = None
    conflicting_type = None
    competing_publisher = None
    typo_subscription = range_publisher = status_subscription = query_server = None
    unresponsive = None
    if not args.foreign:
        sink = Node("fixture_lifecycle_sink")
        executor.add_node(sink)
        baseline_node = duplicate_node()
        executor.add_node(baseline_node)
        source.create_publisher(String, TOPIC, best_effort)
        subscription = sink.create_subscription(String, TOPIC, ignore, best_effort)
        for topic in (TYPE_TOPIC, COMMAND_TOPIC, STATUS_TOPIC, MATCH_TOPIC):
            source.create_publisher(String, topic, 10)
        for topic in (TYPE_TOPIC, COMMAND_TOPIC, RANGE_TOPIC):
            sink.create_subscription(String, topic, ignore, 10)
        typo_subscription = sink.create_subscription(String, MATCH_TOPIC, ignore, 10)
        range_publisher = source.create_publisher(String, RANGE_TOPIC, 10)
        status_subscription = sink.create_subscription(String, STATUS_TOPIC, ignore, 10)
        query_server = source.create_service(Trigger, QUERY_SERVICE, answer_query)
        sink.create_client(Trigger, QUERY_SERVICE)
    pending: queue.SimpleQueue[str] = queue.SimpleQueue()

    def commands() -> None:
        for line in sys.stdin:
            pending.put(line.strip())

    def apply() -> None:
        nonlocal subscription, conflicting_type, duplicate, competing_publisher
        nonlocal typo_subscription, range_publisher, status_subscription, query_server
        nonlocal unresponsive
        try:
            rule, _, change = pending.get_nowait().rpartition(" ")
        except queue.Empty:
            return
        if change not in {"fault", "fixed"}:
            return
        fault = change == "fault"
        if rule == "GRAPH-003" and args.foreign:
            # Fast DDS requires separate participants for endpoints with unlike types.
            if fault:
                assert conflicting_type is None
                conflicting_type = source.create_subscription(
                    Int32, TYPE_TOPIC, ignore, 10
                )
            else:
                assert conflicting_type is not None
                if not source.destroy_subscription(conflicting_type):
                    raise RuntimeError("Could not remove the conflicting subscription")
                conflicting_type = None
        elif rule == "GRAPH-005" and args.foreign:
            if fault:
                assert duplicate is None
                duplicate = duplicate_node()
                executor.add_node(duplicate)
            else:
                assert duplicate is not None
                executor.remove_node(duplicate)
                duplicate.destroy_node()
                duplicate = None
        elif rule in {"", "QOS-001"} and sink is not None:
            assert subscription is not None
            if not sink.destroy_subscription(subscription):
                raise RuntimeError("Could not replace the QoS subscription")
            subscription = sink.create_subscription(
                String, TOPIC, ignore, reliable if fault else best_effort
            )
        elif rule == "GRAPH-001" and sink is not None:
            if fault:
                assert range_publisher is not None
                if not source.destroy_publisher(range_publisher):
                    raise RuntimeError("Could not remove the range publisher")
                range_publisher = None
            else:
                range_publisher = source.create_publisher(String, RANGE_TOPIC, 10)
        elif rule == "GRAPH-002" and sink is not None:
            if fault:
                assert status_subscription is not None
                if not sink.destroy_subscription(status_subscription):
                    raise RuntimeError("Could not remove the status subscription")
                status_subscription = None
            else:
                status_subscription = sink.create_subscription(
                    String, STATUS_TOPIC, ignore, 10
                )
        elif rule == "GRAPH-004" and sink is not None:
            assert typo_subscription is not None
            if not sink.destroy_subscription(typo_subscription):
                raise RuntimeError("Could not replace the temperature subscription")
            typo_subscription = sink.create_subscription(
                String, TYPO_TOPIC if fault else MATCH_TOPIC, ignore, 10
            )
        elif rule == "GRAPH-006" and sink is not None:
            if fault:
                assert competing_publisher is None
                competing_publisher = sink.create_publisher(String, COMMAND_TOPIC, 10)
            else:
                assert competing_publisher is not None
                if not sink.destroy_publisher(competing_publisher):
                    raise RuntimeError("Could not remove the competing publisher")
                competing_publisher = None
        elif rule == "GRAPH-007" and sink is not None:
            if fault:
                assert unresponsive is None
                # The new node advertises its services but has no executor until recovery.
                unresponsive = Node(PARAMETER_NODE, enable_rosout=False)
            else:
                assert unresponsive is not None
                executor.add_node(unresponsive)
        elif rule == "GRAPH-008" and sink is not None:
            if fault:
                assert query_server is not None
                if not source.destroy_service(query_server):
                    raise RuntimeError("Could not remove the query service")
                query_server = None
            else:
                query_server = source.create_service(
                    Trigger, QUERY_SERVICE, answer_query
                )
        else:
            return
        reply = {"phase": change, "clock": time.monotonic()}
        if rule:
            reply["rule"] = rule
        print(json.dumps(reply), flush=True)

    threading.Thread(target=commands, daemon=True).start()
    source.create_timer(0.05, apply)
    try:
        while not shutdown.is_set():
            executor.spin_once(timeout_sec=0.1)
    except (KeyboardInterrupt, ExternalShutdownException):
        pass
    finally:
        nodes = executor.get_nodes()
        executor.shutdown()
        for node in nodes:
            node.destroy_node()
        if unresponsive is not None and unresponsive not in nodes:
            unresponsive.destroy_node()
        rclpy.try_shutdown()


if __name__ == "__main__":
    main()
