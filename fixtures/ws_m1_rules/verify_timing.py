"""Measure graph and QoS detection and resolution in an isolated ROS domain."""

import argparse
import json
import queue
import subprocess
import sys
import threading
import time
from collections.abc import Callable
from contextlib import ExitStack
from datetime import datetime
from pathlib import Path
from typing import TextIO

from lens_core.models import Finding, Snapshot
from lens_core.rules.context import RuleConfig
from lens_server.store import SnapshotStore
from live_rules import require_isolation
from timed_fixture import (
    COMMAND_TOPIC,
    DUPLICATE_NAME,
    MATCH_TOPIC,
    PARAMETER_NODE,
    QUERY_SERVICE,
    RANGE_TOPIC,
    STATUS_TOPIC,
    TOPIC,
    TYPE_TOPIC,
    TYPO_TOPIC,
)
from verify import stop

SOURCE = "fixture-lifecycle"
STRING_TYPE = "std_msgs/msg/String"
RULE_DEFAULTS = RuleConfig()
DETECTION_LIMIT = 5
RECOVERY_LIMIT = 10
PARAMETER_GATE_EVENT = "parameter_gate_monotonic"
QUALIFICATION = {
    "GRAPH-001": ("unpublished_since", RULE_DEFAULTS.unpublished_s),
    "GRAPH-002": ("unsubscribed_since", RULE_DEFAULTS.unsubscribed_s),
    "GRAPH-008": ("unserved_since", RULE_DEFAULTS.unserved_s),
}
CASES = (
    ("QOS-001", TOPIC, False),
    ("GRAPH-003", TYPE_TOPIC, True),
    ("GRAPH-004", MATCH_TOPIC, False),
    ("GRAPH-005", f"/{DUPLICATE_NAME}", True),
    ("GRAPH-006", COMMAND_TOPIC, False),
    ("GRAPH-001", RANGE_TOPIC, False),
    ("GRAPH-002", STATUS_TOPIC, False),
    ("GRAPH-008", QUERY_SERVICE, False),
    ("GRAPH-007", f"/{PARAMETER_NODE}", False),
)


def lines_from(stream: TextIO) -> queue.Queue[str | None]:
    lines: queue.Queue[str | None] = queue.Queue()

    def read() -> None:
        for line in stream:
            lines.put(line)
        lines.put(None)

    threading.Thread(target=read, daemon=True).start()
    return lines


def wait_for(
    lines: queue.Queue[str | None],
    store: SnapshotStore,
    until: float,
    predicate: Callable[[Snapshot], bool],
    label: str,
    *,
    on_parameter_gate: Callable[[float], None] | None = None,
) -> Snapshot:
    while (remaining := until - time.monotonic()) > 0:
        try:
            line = lines.get(timeout=remaining)
        except queue.Empty:
            break
        if line is None:
            raise AssertionError("ROS observer exited during timing verification")
        data = json.loads(line)
        if PARAMETER_GATE_EVENT in data:
            assert on_parameter_gate is not None, "Unexpected third parameter timeout"
            on_parameter_gate(float(data[PARAMETER_GATE_EVENT]))
            continue
        snapshot = Snapshot.model_validate(data)
        store.record(snapshot)
        if predicate(snapshot):
            return snapshot
    raise AssertionError(f"ROS fixture did not reach {label} before the deadline")


def healthy_graph(snapshot: Snapshot) -> bool:
    endpoints = [endpoint for node in snapshot.nodes for endpoint in node.endpoints]
    qos = sorted(
        (endpoint.kind, endpoint.qos.reliability)
        for endpoint in endpoints
        if endpoint.topic == TOPIC
    )
    if qos != [("pub", "best_effort"), ("sub", "best_effort")]:
        return False
    for topic in (TYPE_TOPIC, COMMAND_TOPIC, MATCH_TOPIC, RANGE_TOPIC, STATUS_TOPIC):
        actual = sorted(
            (endpoint.kind, endpoint.type)
            for endpoint in endpoints
            if endpoint.topic == topic
        )
        if actual != [("pub", STRING_TYPE), ("sub", STRING_TYPE)]:
            return False
    return (
        sum(node.fqn == f"/{DUPLICATE_NAME}" for node in snapshot.nodes) == 1
        and all(endpoint.topic != TYPO_TOPIC for endpoint in endpoints)
        and any(
            service.name == QUERY_SERVICE
            for node in snapshot.nodes
            for service in node.services
        )
        and any(
            client.name == QUERY_SERVICE
            for node in snapshot.nodes
            for client in node.clients
        )
    )


def start_fixture(
    stack: ExitStack, *options: str
) -> tuple[TextIO, queue.Queue[str | None]]:
    fixture_path = Path(__file__).with_name("timed_fixture.py")
    fixture = stack.enter_context(
        subprocess.Popen(
            [sys.executable, str(fixture_path), *options],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            text=True,
        )
    )
    stack.callback(stop, fixture)
    assert fixture.stdin is not None and fixture.stdout is not None
    return fixture.stdin, lines_from(fixture.stdout)


def verify_transition(
    rule: str,
    entity: str,
    fixture: tuple[TextIO, queue.Queue[str | None]],
    snapshots: queue.Queue[str | None],
    store: SnapshotStore,
) -> None:
    fixture_input, acknowledgements = fixture

    def accepted(phase: str) -> float:
        print(f"{rule} {phase}", file=fixture_input, flush=True)
        line = acknowledgements.get(timeout=3)
        assert line is not None, f"Fixture exited before acknowledging {rule} {phase}"
        actual = json.loads(line)
        assert actual["phase"] == phase and actual["rule"] == rule
        return float(actual["clock"])

    def open_finding() -> Finding | None:
        return next(
            (
                item
                for item in store.findings(SOURCE)
                if item.rule_id == rule and entity in item.entities and item.evidence
            ),
            None,
        )

    assert open_finding() is None, f"{rule} was already open on the healthy graph"
    field, threshold = QUALIFICATION.get(rule, ("", 0))
    first_absence: datetime | None = None
    parameter_probe = rule == "GRAPH-007"
    parameter_eligible_at: float | None = None

    def record_parameter_gate(eligible_at: float) -> None:
        nonlocal parameter_eligible_at
        assert parameter_eligible_at is None, "Parameter timeout streak restarted"
        parameter_eligible_at = eligible_at

    def detected_after_qualification(snapshot: Snapshot) -> bool:
        nonlocal first_absence
        if field:
            since = getattr(snapshot.observations, field).get(entity)
            if first_absence is None and since is not None:
                first_absence = since
                assert since == snapshot.ts, f"{rule} absence had already been counted"
            assert since == first_absence, f"{rule} absence was not continuous"
            if since is None or (snapshot.ts - since).total_seconds() <= threshold:
                assert open_finding() is None, f"{rule} opened before the age threshold"
        if parameter_probe:
            count = snapshot.observations.parameter_service_timeouts.get(entity, 0)
            if count < RULE_DEFAULTS.parameter_timeout_count:
                assert open_finding() is None, f"{rule} opened before its timeout gate"
            else:
                assert parameter_eligible_at is not None
        return open_finding() is not None

    wall_clock_offset = time.time() - time.monotonic()
    injected = accepted("fault")
    # This budget lets the evidence reach the store even if it misses the SLA.
    opening_budget = 25 if parameter_probe else threshold + 10
    detected = wait_for(
        snapshots,
        store,
        injected + opening_budget,
        detected_after_qualification,
        f"open {rule} finding",
        on_parameter_gate=record_parameter_gate if parameter_probe else None,
    )
    opened_at = time.monotonic()
    total_latency = opened_at - injected
    opened = open_finding()
    assert opened is not None
    eligible_at = injected
    gate = "direct injection"
    if field:
        since = getattr(detected.observations, field)[entity]
        age = (detected.ts - since).total_seconds()
        eligible_at = since.timestamp() - wall_clock_offset + threshold
        payload = opened.evidence[0].payload
        assert isinstance(payload, dict) and payload["observed_seconds"] == age
        gate = f"{threshold:g}s continuous absence"
    elif parameter_probe:
        assert parameter_eligible_at is not None
        eligible_at = parameter_eligible_at
        payload = opened.evidence[0].payload
        assert isinstance(payload, dict)
        assert payload["consecutive_timeouts"] >= RULE_DEFAULTS.parameter_timeout_count
        gate = f"{RULE_DEFAULTS.parameter_timeout_count} consecutive request timeouts"
    post_gate_latency = opened_at - eligible_at
    name = f"{detected.ros_distro} {detected.rmw} live {rule}"
    print(
        f"{name} opened {total_latency:.3f}s after injection and "
        f"{post_gate_latency:.3f}s after eligibility ({gate})",
        flush=True,
    )
    fixed = accepted("fixed")

    def recovered(sample: Snapshot) -> bool:
        if parameter_probe and not any(
            node.fqn == entity
            and any(param.name == "use_sim_time" for param in node.parameters)
            for node in sample.nodes
        ):
            return False
        return healthy_graph(sample) and open_finding() is None

    wait_for(
        snapshots,
        store,
        fixed + RECOVERY_LIMIT,
        recovered,
        f"resolved {rule} finding",
    )
    recovery_latency = time.monotonic() - fixed
    assert any(
        item.id == opened.id and item.status == "resolved"
        for item in store.findings(SOURCE, include_resolved=True)
    )
    print(
        f"{name} resolved {recovery_latency:.3f}s after acknowledged recovery",
        flush=True,
    )
    assert 0 <= post_gate_latency <= total_latency, (
        f"{rule} eligibility clock is invalid"
    )
    assert post_gate_latency <= DETECTION_LIMIT, (
        f"{rule} exceeded the detection deadline"
    )
    assert 0 <= recovery_latency <= RECOVERY_LIMIT, (
        f"{rule} exceeded the recovery deadline"
    )


def observe_with_timeout_timing() -> None:
    """Report eligibility at the production timeout transition on this fixture only."""
    from lens_agent import live

    original = live.NodeReader._failed

    def failed(reader, node, operation, now, *, timed_out=False):
        original(reader, node, operation, now, timed_out=timed_out)
        if (
            timed_out
            and node == f"/{PARAMETER_NODE}"
            and reader._timeouts.get(node) == RULE_DEFAULTS.parameter_timeout_count
        ):
            print(json.dumps({PARAMETER_GATE_EVENT: now}), flush=True)

    live.NodeReader._failed = failed
    sys.argv.pop(1)
    live.main()


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--rule", choices=[case[0] for case in CASES])
    args = parser.parse_args()
    selected = [case for case in CASES if args.rule is None or args.rule == case[0]]
    require_isolation()
    with ExitStack() as stack:
        primary = start_fixture(stack)
        foreign = (
            start_fixture(stack, "--foreign")
            if any(case[2] for case in selected)
            else None
        )
        observer = stack.enter_context(
            subprocess.Popen(
                [
                    sys.executable,
                    str(Path(__file__)),
                    "--observe-timeouts",
                    "--source-id",
                    SOURCE,
                ],
                stdout=subprocess.PIPE,
                text=True,
            )
        )
        stack.callback(stop, observer)
        assert observer.stdout is not None
        snapshots = lines_from(observer.stdout)
        store = SnapshotStore()
        stack.callback(store.close)
        wait_for(
            snapshots, store, time.monotonic() + 20, healthy_graph, "healthy graph"
        )
        for rule, entity, use_foreign in selected:
            fixture = foreign if use_foreign else primary
            assert fixture is not None
            verify_transition(rule, entity, fixture, snapshots, store)


if __name__ == "__main__":
    if sys.argv[1:2] == ["--observe-timeouts"]:
        observe_with_timeout_timing()
    else:
        main()
