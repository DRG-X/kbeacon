"""Assert live collector data from discovery, sampling, and the stdin control path."""

import json
import queue
import subprocess
import sys
import threading
import time

from lens_core.models import Snapshot
from lens_core.rules import evaluate_snapshot


def main() -> None:
    fixture_path = sys.argv[1]
    with (
        subprocess.Popen([fixture_path], stdout=subprocess.DEVNULL) as fixture,
        subprocess.Popen(
            [
                sys.executable,
                "-m",
                "lens_agent.live",
                "--source-id",
                "fixture",
                "--control-stdin",
            ],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            text=True,
        ) as observer,
    ):
        assert observer.stdin is not None and observer.stdout is not None
        stdout = observer.stdout
        lines: queue.Queue[str] = queue.Queue()

        def forward_lines() -> None:
            for line in stdout:
                lines.put(line)
            lines.put("")

        threading.Thread(target=forward_lines, daemon=True).start()
        try:
            first = _await(
                lines, lambda state: bool(_topic(state, "/fixture_pose").stats)
            )
            assert first.source_id == "fixture"
            _command(
                observer,
                {
                    "type": "set_monitor_mode",
                    "topic": "/fixture_pose",
                    "mode": "header_latency",
                },
            )
            profiled = _await(
                lines,
                lambda state: bool(
                    (stats := _topic(state, "/fixture_pose").stats) and stats.latency_ms
                ),
            )
            pose = _topic(profiled, "/fixture_pose")
            assert pose.stats is not None and pose.stats.latency_ms is not None
            assert 0 <= pose.stats.latency_ms.p50 < 150
            assert any(
                sample.frame_id == "fixture_base"
                for sample in pose.stats.header_samples
            )
            assert [window.window_s for window in pose.windows] == [1, 10, 60]
            assert pose.stats.hz_avg is not None and 15 < pose.stats.hz_avg < 25
            assert _topic(profiled, "/fixture_image").stats is None
            assert all(node.fqn != "/_lens_agent" for node in profiled.nodes)
            assert any(
                log.level == "warning" and log.message == "isolated fixture log"
                for log in profiled.logs
            )
            _command(
                observer,
                {
                    "type": "set_monitor_mode",
                    "topic": "/fixture_pose",
                    "mode": "field_sample",
                    "fields": ["pose.position.x"],
                },
            )
            sampled = _await(
                lines, lambda state: bool(_topic(state, "/fixture_pose").samples)
            )
            samples = _topic(sampled, "/fixture_pose").samples
            assert 1 <= len(samples) <= 2
            assert samples[-1].value == {"pose.position.x": 1.25}
            nodes = {node.fqn: node for node in sampled.nodes}
            assert nodes["/fixture_lifecycle"].lifecycle_state == "unconfigured"
            params = {
                param.name: param.value for param in nodes["/live_fixture"].parameters
            }
            assert params["gain"] == 1.25
            assert params["fixture_token"] == "<redacted>"
            assert "/live_fixture" in sampled.clock.system_time_nodes
            assert sampled.clock.clock_present is False
            assert nodes["/live_fixture"].pid == fixture.pid
            frames = {frame.id: frame for frame in sampled.tf.frames}
            dynamic, static = frames["fixture_base"], frames["fixture_camera"]
            assert not dynamic.is_static and dynamic.rate_hz and dynamic.rate_hz > 15
            assert dynamic.earliest_stamp is not None and dynamic.last_stamp is not None
            assert dynamic.earliest_stamp < dynamic.last_stamp
            assert (
                dynamic.latest_transform is not None
                and dynamic.latest_transform.translation == (1.25, 0, 0)
            )
            assert static.is_static and static.latest_transform is not None
            assert static.latest_transform.translation == (0, 0, 2)
            assert (
                sampled.monitoring is not None and sampled.monitoring.bandwidth_bytes_s
            )
            _command(
                observer,
                {
                    "type": "set_monitor_mode",
                    "topic": "/fixture_image",
                    "mode": "field_sample",
                },
            )
            heavy = _await(
                lines, lambda state: bool(_topic(state, "/fixture_image").samples)
            )
            sample = _topic(heavy, "/fixture_image").samples[-1]
            assert sample.truncated and isinstance(sample.value, dict)
            assert sample.value["serialized_bytes"] > 131072
            faults = _await(lines, _expected_findings)
            print(
                f"{faults.ros_distro} {faults.rmw} live collectors and GRAPH-001/TF-003 passed"
            )
        finally:
            observer.terminate()
            fixture.terminate()


def _expected_findings(snapshot: Snapshot) -> bool:
    findings = evaluate_snapshot(snapshot)
    return any(
        item.rule_id == "GRAPH-001" and "/fixture_unpublished" in item.entities
        for item in findings
    ) and any(
        item.rule_id == "TF-003" and "fixture_stale" in item.entities
        for item in findings
    )


def _await(lines, predicate):
    deadline = time.monotonic() + 18
    snapshot = None
    while (remaining := deadline - time.monotonic()) > 0:
        try:
            line = lines.get(timeout=remaining)
        except queue.Empty:
            break
        assert line, "live observer exited before emitting the expected data"
        snapshot = Snapshot.model_validate_json(line)
        try:
            if predicate(snapshot):
                return snapshot
        except StopIteration:
            continue
    if snapshot is None:
        raise AssertionError("live observer produced no snapshots before timeout")
    modes = {
        topic.name: topic.stats.monitor_mode if topic.stats is not None else None
        for topic in snapshot.topics
    }
    raise AssertionError(
        f"live observer timed out with topic modes {modes} and observer budget {snapshot.monitoring}"
    )


def _topic(state, name):
    return next(topic for topic in state.topics if topic.name == name)


def _command(observer, command):
    observer.stdin.write(json.dumps(command) + "\n")
    observer.stdin.flush()


if __name__ == "__main__":
    main()
