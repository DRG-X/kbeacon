"""Verify M1 rule outcomes against unmodified live observer snapshots."""

import argparse
import json
import os
import queue
import subprocess
import sys
import threading
import time
from contextlib import ExitStack
from dataclasses import dataclass, field
from pathlib import Path
from tempfile import TemporaryFile
from typing import BinaryIO

from lens_core.models import Finding, Snapshot
from lens_core.rules import evaluate_snapshot
from lens_core.rules.context import RuleConfig
from lens_server.knowledge import log_signatures
from live_rules import POSE_FRAME, require_isolation


@dataclass(frozen=True)
class Suite:
    file: str
    expected: dict[str, str]
    settings: RuleConfig
    healthy_seconds: int
    modes: dict[str, str] = field(default_factory=dict)


FRAME_FAULTS = {
    "prefix_drift": {POSE_FRAME, "base"},
    "leading_slash": {"/fixture_laser"},
    "case_variants": {"fixture_arm", "fixture_Arm"},
}


SUITES = {
    "graph": Suite(
        file="live_rules.py",
        expected={
            "GRAPH-002": "/fixture_unused",
            "GRAPH-003": "/fixture_graph_types",
            "GRAPH-004": "/fixture_signl",
            "GRAPH-005": "/fixture_duplicate",
            "GRAPH-006": "/fixture_cmd",
            "GRAPH-007": "/fixture_unresponsive",
            "GRAPH-008": "/fixture_trigger",
            "QOS-001": "/fixture_reliability",
            "QOS-002": "/fixture_durability",
            "QOS-003": "/fixture_deadline",
            "QOS-004": "/fixture_liveliness",
            "QOS-005": "/fixture_camera",
            "QOS-006": "/map",
            "TIME-001": "/fixture_m1_sink",
            "TIME-002": "/clock",
            "TIME-004": "/fixture_header",
            "TF-002": "/fixture_header",
            "TF-010": POSE_FRAME,
            "LOG-001": "/fixture_m1_source",
            "LOG-002": "/fixture_m1_source",
        },
        settings=RuleConfig(command_topics=frozenset({"/fixture_cmd"})),
        healthy_seconds=36,
        modes={"/fixture_camera": "rate_only", "/fixture_header": "header_latency"},
    ),
    "tf-perf": Suite(
        file="tf_perf.py",
        expected={
            "TF-001": "odom",
            "TF-004": "fixture_conflict",
            "TF-005": "fixture_future",
            "TF-006": "fixture_calibration",
            "TF-007": "fixture_cycle_a",
            "PERF-001": "/fixture_rate",
            "PERF-002": "/fixture_jitter",
            "PERF-004": "/fixture_bandwidth",
        },
        settings=RuleConfig(
            static_frames=frozenset({"fixture_calibration"}),
            expected_rates={"/fixture_rate": 20},
            periodic_topics=frozenset({"/fixture_jitter"}),
        ),
        healthy_seconds=12,
    ),
}


def matches(findings: list[Finding], suite: Suite) -> set[str]:
    return {
        finding.rule_id
        for finding in findings
        if suite.expected.get(finding.rule_id) in finding.entities and finding.evidence
    }


def stop(process: subprocess.Popen) -> None:
    if process.poll() is None:
        process.terminate()
        try:
            process.wait(timeout=5)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait(timeout=5)


def tail(logs: BinaryIO) -> str:
    end = logs.seek(0, os.SEEK_END)
    logs.seek(max(0, end - 4000))
    return logs.read().decode(errors="replace")


def verify_healthy(suite: Suite, snapshot: Snapshot, covered: set[str]) -> None:
    expected_nodes = {"/fixture_m1_source", "/fixture_m1_sink"}
    assert expected_nodes <= {node.fqn for node in snapshot.nodes}, (
        "Incomplete graph discovery"
    )
    monitored = {topic.name: topic.stats for topic in snapshot.topics if topic.stats}
    if suite.file == "live_rules.py":
        assert expected_nodes <= set(snapshot.clock.system_time_nodes), (
            "Healthy parameter values unobserved"
        )
        assert {"/fixture_header", "/fixture_camera"} <= covered, (
            f"Healthy samples not observed at the required thresholds: {sorted(covered)}"
        )
        assert {POSE_FRAME, "fixture_laser", "fixture_arm", "fixture_gripper"} <= {
            frame.id for frame in snapshot.tf.frames
        }, "Healthy TF naming controls unobserved"
    else:
        assert {"odom", "fixture_calibration"} <= {
            frame.id for frame in snapshot.tf.frames
        }, "Healthy transforms unobserved"
        observed = monitored["/fixture_rate"].hz_avg
        assert observed is not None and observed >= 14, "Healthy rate stream unobserved"


def observe(suite: Suite, scenario: str, timeout: int) -> None:
    directory = Path(__file__).resolve().parent
    with ExitStack() as stack:
        logs = stack.enter_context(TemporaryFile())
        fixture_argv = [sys.executable, str(directory / suite.file), scenario]
        fixture = stack.enter_context(
            subprocess.Popen(
                fixture_argv,
                stdout=subprocess.DEVNULL,
                stderr=logs,
            )
        )
        stack.callback(stop, fixture)
        participants = [fixture]
        if scenario == "fault" and suite.file == "live_rules.py":
            # Fast DDS forbids different types for one DDS topic in a participant;
            # independent processes reproduce the real type mismatch.
            foreign = stack.enter_context(
                subprocess.Popen(
                    [*fixture_argv, "--foreign-type-subscriber"],
                    stdout=subprocess.DEVNULL,
                    stderr=logs,
                )
            )
            stack.callback(stop, foreign)
            participants.append(foreign)
        observer = stack.enter_context(
            subprocess.Popen(
                [
                    sys.executable,
                    "-m",
                    "lens_agent.live",
                    "--source-id",
                    scenario,
                    "--control-stdin",
                ],
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                text=True,
            )
        )
        stack.callback(stop, observer)
        assert observer.stdin is not None and observer.stdout is not None
        output = observer.stdout
        lines: queue.Queue[str | None] = queue.Queue()

        def read() -> None:
            for line in output:
                lines.put(line)
            lines.put(None)

        threading.Thread(target=read, daemon=True).start()
        limit = (
            min(timeout, suite.healthy_seconds) if scenario == "healthy" else timeout
        )
        start = time.monotonic()
        evidence: set[str] = set()
        required_frames = set(FRAME_FAULTS) if "TF-010" in suite.expected else set()
        covered: set[str] = set()
        configured: set[str] = set()
        signatures = log_signatures()
        last = None
        while (remaining := start + limit - time.monotonic()) > 0:
            try:
                line = lines.get(timeout=remaining)
            except queue.Empty:
                break
            if line is None or any(
                process.poll() is not None for process in participants
            ):
                raise AssertionError(
                    f"A fixture process exited early in {scenario}:\n{tail(logs)}"
                )
            snapshot = Snapshot.model_validate_json(line)
            last = snapshot
            for topic in snapshot.topics:
                if topic.name in suite.modes and topic.name not in configured:
                    print(
                        json.dumps(
                            {
                                "type": "set_monitor_mode",
                                "topic": topic.name,
                                "mode": suite.modes[topic.name],
                            }
                        ),
                        file=observer.stdin,
                        flush=True,
                    )
                    configured.add(topic.name)
            findings = evaluate_snapshot(
                snapshot, settings=suite.settings, log_signatures=signatures
            )
            if scenario == "healthy":
                if time.monotonic() - start > 6:
                    for topic in snapshot.topics:
                        stats = topic.stats
                        if stats is not None and (
                            (topic.name == "/fixture_header" and stats.header_samples)
                            or (
                                topic.name == "/fixture_camera"
                                and stats.bw_bytes_s > 1e6
                            )
                        ):
                            covered.add(topic.name)
                    unexpected = matches(findings, suite)
                    if required_frames and any(
                        item.rule_id == "TF-010" for item in findings
                    ):
                        unexpected.add("TF-010")
                    if unexpected:
                        details = [
                            {
                                "rule_id": item.rule_id,
                                "entities": item.entities,
                                "evidence": [
                                    evidence.payload for evidence in item.evidence
                                ],
                            }
                            for item in findings
                            if item.rule_id in unexpected
                        ]
                        raise AssertionError(
                            "Healthy fixture produced targeted findings: "
                            + json.dumps(details, sort_keys=True)
                        )
                continue
            for item in findings:
                if item.rule_id != "TF-010":
                    continue
                for proof in item.evidence:
                    reason = proof.payload.get("reason")
                    if (
                        isinstance(reason, str)
                        and reason in required_frames
                        and set(item.entities) == FRAME_FAULTS[reason]
                    ):
                        required_frames.remove(reason)
                        print(f"{snapshot.rmw} TF-010 verified {reason}", flush=True)
            new = matches(findings, suite) - evidence
            if new:
                print(
                    f"{snapshot.ros_distro} {snapshot.rmw} observed: {', '.join(sorted(new))}",
                    flush=True,
                )
                evidence.update(new)
            if evidence == suite.expected.keys() and not required_frames:
                break
        if last is None:
            raise AssertionError(f"No observer snapshot for {scenario}:\n{tail(logs)}")
        assert configured == suite.modes.keys(), "Fixture topics were not observed"
        if scenario == "healthy":
            verify_healthy(suite, last, covered)
            print(
                f"{last.ros_distro} {last.rmw} healthy fixture stayed silent on {len(suite.expected)} injected subjects",
                flush=True,
            )
        else:
            missing = suite.expected.keys() - evidence
            missing.update(f"TF-010/{reason}" for reason in required_frames)
            if missing:
                detail = [
                    (
                        node.fqn,
                        [
                            endpoint.model_dump()
                            for endpoint in node.endpoints
                            if endpoint.topic.startswith("/fixture_")
                        ],
                    )
                    for node in last.nodes
                ]
                print(
                    f"Last clock state: {last.clock}; monitoring: {last.monitoring}; observations: {last.observations}",
                    file=sys.stderr,
                )
                print(f"Last fixture endpoint data: {detail}", file=sys.stderr)
                raise AssertionError(
                    f"Missing positive live evidence: {sorted(missing)}\n{tail(logs)}"
                )
            print(
                f"{last.ros_distro} {last.rmw} all {len(evidence)} live fault checks passed for {suite.file}",
                flush=True,
            )


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--timeout", type=int, default=48)
    parser.add_argument("--suite", choices=("all", *SUITES), default="all")
    parser.add_argument(
        "--fault-only", action="store_true", help="Run only positive scenarios"
    )
    args = parser.parse_args()
    if args.timeout <= 36:
        parser.error(
            "timeout must allow the 30-second default publisher observation window"
        )
    require_isolation()
    selected = SUITES.values() if args.suite == "all" else (SUITES[args.suite],)
    for suite in selected:
        observe(suite, "fault", args.timeout)
        if not args.fault_only:
            observe(suite, "healthy", args.timeout)


if __name__ == "__main__":
    main()
