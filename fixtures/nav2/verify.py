"""Verify a headless, network-isolated Nav2 TurtleBot3 simulation."""

import argparse
import json
import math
import os
import pstats
import queue
import re
import signal
import socket
import statistics
import subprocess
import sys
import threading
import time
from collections import Counter, deque
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import TextIO
from xml.etree.ElementTree import ParseError

import yaml
from autonomous_profile import configure_autonomous_profile, configure_simulated_lidar
from lens_core.models import Snapshot
from lens_core.rules import evaluate_snapshot
from lens_server.knowledge import log_signatures
from mission import GOAL_LIMIT, START_XY, STARTUP_LIMIT, verify_mission_map
from payload_footprint import configure_footprint_padding
from velocity_mux import inspect_velocity_route, mux_parameters

READY_LIMIT = 120
WARMUP_SECONDS = 60
MEASURE_SECONDS = 15
FULL_REFRESH_SECONDS = 70
SOAK_SECONDS = 24 * 60 * 60
SOAK_HEARTBEAT_SECONDS = 5 * 60
SPAWN_X, SPAWN_Y = START_XY
GAZEBO_EXIT = re.compile(r"^\[ERROR\] \[gz-\d+\]: process has died\b.*\bgz sim\b")


def _stop(process: subprocess.Popen, *, profiling: bool = False) -> None:
    if process.poll() is None:
        process.send_signal(signal.SIGINT if profiling else signal.SIGTERM)
        try:
            process.wait(timeout=10)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait(timeout=5)


def _log_failure(*paths: Path) -> None:
    for path in paths:
        startup_errors: list[str] = []
        tail: deque[str] = deque(maxlen=30)
        with path.open(encoding="utf-8", errors="replace") as stream:
            for line in stream:
                tail.append(line)
                if len(startup_errors) < 12 and any(
                    marker in line for marker in ("[ERROR]", "[FATAL]", "[Err]")
                ):
                    startup_errors.append(line)
        print(
            "".join(line for line in startup_errors if line not in tail)
            + "".join(tail),
            file=sys.stderr,
            end="",
        )


def _read_gazebo_exit(log: TextIO) -> str | None:
    while True:
        position = log.tell()
        line = log.readline()
        if not line:
            return None
        if not line.endswith("\n"):
            # The writer may still be appending this line.
            log.seek(position)
            return None
        if GAZEBO_EXIT.match(line):
            return line.rstrip()


def _wait_for_mission(
    process: subprocess.Popen, report: Path, launch_log: TextIO
) -> dict:
    deadline = time.monotonic() + STARTUP_LIMIT + GOAL_LIMIT + 5
    while time.monotonic() < deadline:
        if failure := _read_gazebo_exit(launch_log):
            raise RuntimeError(f"Gazebo exited before observer startup\n{failure}")
        if process.poll() is not None:
            raise RuntimeError(
                f"Navigation smoke mission exited with status {process.returncode}"
            )
        if report.is_file():
            outcome = json.loads(report.read_bytes())
            if not isinstance(outcome, dict) or outcome.get("status") != "succeeded":
                raise RuntimeError("Navigation smoke mission did not report success")
            return outcome
        time.sleep(0.1)
    raise RuntimeError(
        "Navigation smoke mission exceeded its startup and goal time limits"
    )


def _stream_rates(snapshot: Snapshot) -> dict[str, float]:
    """Require current traffic, even if the longer rolling average is positive."""
    rates = {"/clock": 0.0, "/tf": 0.0, "/scan": 0.0}
    for topic in snapshot.topics:
        if topic.name not in rates:
            continue
        stats = next((win for win in topic.windows if win.window_s == 1), topic.stats)
        if (
            stats is not None
            and not stats.window_approximate
            and stats.window_s == 1
            and stats.msg_count > 0
            and stats.hz_avg is not None
            and math.isfinite(stats.hz_avg)
            and stats.hz_avg > 0
        ):
            rates[topic.name] = stats.hz_avg
    return rates


def _readiness(snapshot: Snapshot) -> dict:
    navigator = next(
        (node for node in snapshot.nodes if node.fqn == "/bt_navigator"), None
    )
    scan = next((topic for topic in snapshot.topics if topic.name == "/scan"), None)
    clock = next((topic for topic in snapshot.topics if topic.name == "/clock"), None)
    clock_stats = clock.stats if clock is not None else None
    return {
        "navigator": navigator.lifecycle_state if navigator else None,
        "clock_present": snapshot.clock.clock_present,
        "clock_hz": clock_stats.hz_avg
        if clock_stats
        and clock_stats.msg_count > 0
        and math.isfinite(clock_stats.hz_avg)
        else 0.0,
        "scan_samples": scan.stats.msg_count if scan and scan.stats else 0,
        "scan_visible": scan is not None,
        "scan_demoted": snapshot.monitoring is not None
        and "/scan" in snapshot.monitoring.demoted_topics,
    }


def measure(
    observer: subprocess.Popen,
    measurement_seconds: int,
    *,
    phase_profile: bool = False,
    include_snapshot: bool = False,
    velocity_mux: bool = False,
    require_resources: bool = False,
    report_events: bool = False,
) -> dict:
    assert observer.stdout is not None
    output = observer.stdout
    queue_of_lines: queue.Queue[bytes | None] = queue.Queue(maxsize=8)

    def receive() -> None:
        for line in output:
            queue_of_lines.put(line)
        queue_of_lines.put(None)

    threading.Thread(target=receive, daemon=True).start()
    started = time.monotonic()
    deadline = started + READY_LIMIT + WARMUP_SECONDS + measurement_seconds
    ready_at = None
    next_heartbeat = 0
    sample_count = max_errors = max_warnings = 0
    demoted_scan_samples = 0
    completed = False
    cpu_values: list[float] = []
    memory_values: list[int] = []
    clock_rates: list[float] = []
    stream_min_hz: dict[str, float] = {}
    maximum_findings_by_rule: Counter[str] = Counter()
    examples_by_rule: dict[str, list[str]] = {}
    information_rule_ids: set[str] = set()
    demoted_topics: set[str] = set()
    signatures = log_signatures()
    last_snapshot = None
    velocity_route = None
    while (now := time.monotonic()) < deadline:
        raw = queue_of_lines.get(timeout=min(10, max(1, deadline - now)))
        if raw is None:
            raise RuntimeError("The ROS observer exited unexpectedly")
        snapshot = Snapshot.model_validate_json(raw)
        if phase_profile and last_snapshot is None:
            observer.send_signal(signal.SIGUSR1)
        last_snapshot = snapshot
        readiness = _readiness(snapshot)
        ready = (
            readiness["navigator"] == "active"
            and readiness["clock_present"]
            and readiness["clock_hz"] > 0
            and readiness["scan_visible"]
            and (
                readiness["scan_samples"] > 0
                or (ready_at is not None and readiness["scan_demoted"])
            )
        )
        if report_events:
            monitoring = snapshot.monitoring
            elapsed = now - ready_at - WARMUP_SECONDS if ready_at is not None else -1
            event = {
                "timestamp": snapshot.ts.isoformat(),
                "observer_pid": observer.pid,
                "ready": ready,
                "phase": "measurement" if elapsed >= 0 else "warmup",
                "elapsed_seconds": round(now - started, 3),
                "cpu_percent": monitoring.cpu_percent if monitoring else None,
                "rss_bytes": monitoring.memory_bytes if monitoring else None,
                "bandwidth_bytes_s": monitoring.bandwidth_bytes_s
                if monitoring
                else None,
                "demoted_topics": monitoring.demoted_topics if monitoring else [],
                "hz": _stream_rates(snapshot),
            }
            if not ready or elapsed < 0:
                print("KBEACON_SAMPLE " + json.dumps(event), flush=True)
        if not ready:
            ready_at = None
            if now - started >= READY_LIMIT and not sample_count:
                raise RuntimeError(f"Nav2 did not maintain readiness: {readiness}")
            if sample_count:
                raise RuntimeError(
                    f"Nav2 lost readiness during measurement: {readiness}"
                )
            continue
        if ready_at is None:
            ready_at = now
            print(f"Nav2 became ready in {ready_at - started:.2f}s", flush=True)
        if now - ready_at < WARMUP_SECONDS:
            continue
        if velocity_mux:
            velocity_route, problems = inspect_velocity_route(
                lambda topic, kind: (
                    (end.node_fqn, end.type)
                    for node in snapshot.nodes
                    for end in node.endpoints
                    if end.topic == topic and end.kind == kind
                )
            )
            if problems:
                raise RuntimeError(
                    "Velocity route failed during observation: " + " | ".join(problems)
                )
        findings = evaluate_snapshot(snapshot, log_signatures=signatures)
        if report_events:
            event["findings"] = [
                {
                    "rule": item.rule_id,
                    "severity": item.severity,
                    "entities": item.entities,
                }
                for item in findings
            ]
            print("KBEACON_SAMPLE " + json.dumps(event), flush=True)
        max_errors = max(
            max_errors, sum(item.severity in {"critical", "error"} for item in findings)
        )
        max_warnings = max(
            max_warnings, sum(item.severity == "warning" for item in findings)
        )
        sample_findings: Counter[str] = Counter()
        for item in findings:
            if item.severity == "info":
                information_rule_ids.add(item.rule_id)
            else:
                sample_findings[item.rule_id] += 1
                examples_by_rule.setdefault(item.rule_id, item.entities[:6])
        maximum_findings_by_rule |= sample_findings
        clock_rates.append(readiness["clock_hz"])
        for name, rate in _stream_rates(snapshot).items():
            stream_min_hz[name] = min(stream_min_hz.get(name, rate), rate)
        monitoring = snapshot.monitoring
        if require_resources or measurement_seconds == SOAK_SECONDS:
            if monitoring is None or not monitoring.memory_bytes:
                raise RuntimeError("The observer did not report RSS during measurement")
            if monitoring.cpu_percent is None or not math.isfinite(
                monitoring.cpu_percent
            ):
                raise RuntimeError(
                    "The observer did not report finite CPU during measurement"
                )
        if monitoring:
            demoted_topics.update(monitoring.demoted_topics)
            if monitoring.cpu_percent is not None:
                cpu_values.append(monitoring.cpu_percent)
            if monitoring.memory_bytes:
                memory_values.append(monitoring.memory_bytes)
        sample_count += 1
        demoted_scan_samples += int(readiness["scan_demoted"])
        elapsed = now - ready_at - WARMUP_SECONDS
        if measurement_seconds == SOAK_SECONDS and elapsed >= next_heartbeat:
            print(
                "Nav2 soak "
                + json.dumps(
                    {
                        "observer_pid": observer.pid,
                        "elapsed_seconds": round(elapsed, 3),
                        "target_seconds": measurement_seconds,
                        "samples": sample_count,
                        "clock_hz": readiness["clock_hz"],
                        "rss_peak_bytes": max(memory_values, default=None),
                    }
                ),
                flush=True,
            )
            next_heartbeat = elapsed + SOAK_HEARTBEAT_SECONDS
        if elapsed >= measurement_seconds:
            completed = True
            break
    if not completed or last_snapshot is None or not cpu_values or not memory_values:
        raise RuntimeError("No complete observation period after the Nav2 warmup")
    baseline = statistics.median(memory_values[:60])
    peak_rss = max(memory_values)
    result = {
        "distro": last_snapshot.ros_distro,
        "rmw": last_snapshot.rmw,
        "warmup_seconds": WARMUP_SECONDS,
        "measurement_seconds": measurement_seconds,
        "elapsed_seconds": round(elapsed, 3),
        "samples": sample_count,
        "stream_min_hz": stream_min_hz,
        "active_streams": all(rate > 0 for rate in stream_min_hz.values()),
        "scan_demoted_samples": demoted_scan_samples,
        "demoted_topics": sorted(demoted_topics),
        "max_errors": max_errors,
        "max_warnings": max_warnings,
        "finding_rule_ids": sorted(maximum_findings_by_rule),
        "information_rule_ids": sorted(information_rule_ids),
        "max_findings_by_rule": dict(sorted(maximum_findings_by_rule.items())),
        "finding_entity_examples": dict(sorted(examples_by_rule.items())),
        "last_warning_findings": [
            {"rule_id": finding.rule_id, "entities": finding.entities}
            for finding in findings
            if finding.severity == "warning"
        ],
        "clock_mean_hz": round(statistics.mean(clock_rates), 3),
        "clock_min_hz": round(min(clock_rates), 3),
        "system_time_nodes": last_snapshot.clock.system_time_nodes,
        "sim_time_nodes": last_snapshot.clock.sim_time_nodes,
        "observer_cpu_mean_percent": round(statistics.mean(cpu_values), 3),
        "observer_cpu_max_percent": max(cpu_values),
        "observer_cpu_samples": len(cpu_values),
        "observer_rss_max_bytes": peak_rss,
        "observer_rss_samples": len(memory_values),
        "observer_rss_initial_median_bytes": baseline,
        "observer_rss_peak_growth_percent": 100 * (peak_rss - baseline) / baseline,
    }
    if include_snapshot:
        result["last_snapshot"] = last_snapshot.model_dump(mode="json")
    if velocity_route is not None:
        result["velocity_route"] = velocity_route
    return result


def _resources_within_budget(result: dict, *, soak: bool) -> bool:
    return (
        result["active_streams"]
        and not result["demoted_topics"]
        and result["observer_cpu_max_percent"] < 5
        and result["observer_rss_max_bytes"] <= 150_000_000
        and (not soak or result["observer_rss_peak_growth_percent"] <= 5)
    )


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument(
        "--profile", action="store_true", help="print observer cProfile results"
    )
    mode.add_argument(
        "--phase-profile",
        action="store_true",
        help="attribute observer CPU beginning with warmup",
    )
    mode.add_argument(
        "--soak", action="store_true", help="run the 24 hour resource check"
    )
    parser.add_argument(
        "--full-refresh",
        action="store_true",
        help="observe 70 seconds after warmup to include a full parameter refresh cycle",
    )
    parser.add_argument(
        "--check-resources", action="store_true", help="also check observer CPU and RSS"
    )
    parser.add_argument(
        "--report-events",
        action="store_true",
        help="stream observation records to the soak runner",
    )
    parser.add_argument(
        "--include-snapshot",
        action="store_true",
        help="include the final captured graph in the report",
    )
    parser.add_argument(
        "--autonomous-fixture",
        action="store_true",
        help="use fixed planner and controller IDs and known-pose docking without teleoperation",
    )
    parser.add_argument(
        "--navigation-smoke",
        action="store_true",
        help="require a real simulated pose goal to succeed before warming up the observer",
    )
    parser.add_argument(
        "--velocity-mux",
        action="store_true",
        help="require the explicit velocity route and a successful navigation smoke mission",
    )
    parser.add_argument(
        "--payload-footprint",
        action="store_true",
        help="verify an enlarged payload footprint on both costmaps before the smoke goal",
    )
    parser.add_argument(
        "--staged-bringup",
        action="store_true",
        help="start localization and navigation separately for a navigation smoke run",
    )
    parser.add_argument(
        "--amcl-transform-tolerance",
        type=float,
        help="set AMCL transform tolerance in seconds for a navigation smoke run",
    )
    parser.add_argument(
        "--simulated-lidar-rate",
        type=float,
        help="set the Gazebo TurtleBot3 lidar scan rate in Hz for a navigation smoke run",
    )
    args = parser.parse_args()
    if args.full_refresh and (args.soak or args.profile):
        parser.error("Use --full-refresh for the short gate or its phase profile")
    duration = MEASURE_SECONDS
    if args.soak:
        duration = SOAK_SECONDS
    elif args.full_refresh:
        duration = FULL_REFRESH_SECONDS
        args.check_resources |= not args.phase_profile
    navigation_smoke = (
        args.navigation_smoke
        or args.velocity_mux
        or args.payload_footprint
        or args.staged_bringup
    )
    profiling = args.profile or args.phase_profile
    if profiling and args.check_resources:
        parser.error("Measure resources in a separate run from profiling")
    tolerance = args.amcl_transform_tolerance
    if tolerance is not None and (
        not navigation_smoke or not math.isfinite(tolerance) or tolerance <= 0
    ):
        parser.error("Provide a positive finite AMCL tolerance with --navigation-smoke")
    lidar_rate = args.simulated_lidar_rate
    if lidar_rate is not None and (
        not navigation_smoke or not math.isfinite(lidar_rate) or lidar_rate <= 0
    ):
        parser.error(
            "Provide a positive finite simulated lidar rate with --navigation-smoke"
        )
    if {name for _, name in socket.if_nameindex()} != {"lo"}:
        raise SystemExit("Start the simulation in a network-disabled container")
    with TemporaryDirectory(prefix="roslens-nav2-") as directory:
        root = Path(directory)
        config = Path("/opt/ros/jazzy/share/nav2_bringup/params/nav2_params.yaml")
        params = yaml.safe_load(config.read_text(encoding="utf-8"))
        amcl = params["amcl"]["ros__parameters"]
        amcl.update(
            set_initial_pose=not navigation_smoke,
            initial_pose={"x": SPAWN_X, "y": SPAWN_Y, "z": 0.0, "yaw": 0.0},
        )
        if tolerance is not None:
            amcl["transform_tolerance"] = tolerance
        launch_options = []
        if lidar_rate is not None:
            model = root / "gz_waffle.sdf.xacro"
            source_model = config.parents[2] / "nav2_minimal_tb3_sim/urdf" / model.name
            try:
                configure_simulated_lidar(source_model, model, lidar_rate)
            except (OSError, ParseError, ValueError) as exc:
                parser.error(f"Simulated lidar profile: {exc}")
            launch_options.append(f"robot_sdf:={model}")
        if args.staged_bringup:
            launch_options.append("autostart:=false")
        if navigation_smoke:
            try:
                map_path = verify_mission_map(config.parents[1] / "maps")
            except (FileNotFoundError, ValueError) as exc:
                parser.error(f"Navigation smoke mission: {exc}")
            launch_options.append(f"map:={map_path}")
        if args.velocity_mux:
            params["twist_mux"] = {"ros__parameters": mux_parameters()}
            launch_options.append("velocity_mux:=true")
        if args.payload_footprint:
            try:
                configure_footprint_padding(params)
            except (KeyError, TypeError, ValueError) as exc:
                parser.error(f"Payload footprint profile: {exc}")
        if args.autonomous_fixture:
            installed_trees = config.parents[2] / "nav2_bt_navigator" / "behavior_trees"
            try:
                configure_autonomous_profile(params, installed_trees, root)
            except (OSError, KeyError, TypeError, ValueError) as exc:
                parser.error(f"Autonomous fixture profile: {exc}")
        params_path = root / "nav2.yaml"
        params_path.write_text(yaml.safe_dump(params), encoding="utf-8")
        with (
            (root / "nav2.log").open("w+") as nav_log,
            (root / "observer.log").open("w+") as agent_log,
            (root / "mission.log").open("w+") as mission_log,
        ):
            launch = subprocess.Popen(
                [
                    "ros2",
                    "launch",
                    str(Path(__file__).with_name("simulation.launch.py")),
                    f"x_pose:={SPAWN_X}",
                    f"y_pose:={SPAWN_Y}",
                    f"params_file:={params_path}",
                    *launch_options,
                ],
                stdout=nav_log,
                stderr=subprocess.STDOUT,
            )
            profile = root / "observer.prof"
            command = [sys.executable]
            if args.profile:
                command.extend(("-m", "cProfile", "-o", str(profile)))
            if args.phase_profile:
                command.append(str(Path(__file__).with_name("phase_profile.py")))
            else:
                command.extend(("-m", "lens_agent.live"))
            command.extend(("--source-id", "nav2-simulation"))
            observer = mission = None
            mission_outcome = None
            try:
                if navigation_smoke:
                    mission_report = root / "mission.json"
                    mission = subprocess.Popen(
                        [
                            sys.executable,
                            str(Path(__file__).with_name("mission.py")),
                            str(mission_report),
                            *(["--velocity-mux"] if args.velocity_mux else []),
                            *(
                                ["--payload-footprint"]
                                if args.payload_footprint
                                else []
                            ),
                            *(["--staged-bringup"] if args.staged_bringup else []),
                        ],
                        stdout=mission_log,
                        stderr=subprocess.STDOUT,
                    )
                    with (root / "nav2.log").open(
                        encoding="utf-8", errors="replace"
                    ) as launch_log:
                        mission_outcome = _wait_for_mission(
                            mission, mission_report, launch_log
                        )
                    print(
                        f"Navigation smoke mission succeeded: {json.dumps(mission_outcome)}",
                        flush=True,
                    )
                observer = subprocess.Popen(
                    command,
                    stdout=subprocess.PIPE,
                    stderr=agent_log,
                    env=os.environ.copy(),
                )
                result = measure(
                    observer,
                    duration,
                    phase_profile=args.phase_profile,
                    include_snapshot=args.include_snapshot,
                    velocity_mux=args.velocity_mux,
                    require_resources=args.check_resources,
                    report_events=args.report_events,
                )
                if mission is not None and mission.poll() is not None:
                    raise RuntimeError(
                        "Navigation smoke client exited before the end of observation"
                    )
            except (OSError, RuntimeError, queue.Empty, ValueError) as exc:
                _log_failure(
                    root / "nav2.log", root / "observer.log", root / "mission.log"
                )
                print(str(exc), file=sys.stderr)
                return 1
            finally:
                if observer is not None:
                    _stop(observer, profiling=profiling)
                if mission is not None:
                    _stop(mission)
                _stop(launch)
            result["fixture_profile"] = (
                "autonomous" if args.autonomous_fixture else "default"
            )
            if mission_outcome is not None:
                result["navigation_smoke"] = mission_outcome
            result["amcl_transform_tolerance_seconds"] = amcl["transform_tolerance"]
            if lidar_rate is not None:
                result["simulated_lidar_rate_hz"] = lidar_rate
            result["profiled"] = profiling
            if args.phase_profile:
                agent_log.seek(0)
                prefix = "ROSLENS_PHASE_PROFILE "
                reports = [
                    json.loads(line.removeprefix(prefix))
                    for line in agent_log
                    if line.startswith(prefix)
                ]
                if len(reports) != 1:
                    print("Observer did not produce a phase profile", file=sys.stderr)
                    return 1
                result["phase_profile"] = reports[0]
            if args.report_events:
                print("KBEACON_RESULT " + json.dumps(result), flush=True)
            else:
                print(json.dumps(result, indent=2))
            if args.phase_profile:
                return 0
            if args.profile:
                if not profile.is_file():
                    print("Observer did not produce a profile", file=sys.stderr)
                    return 1
                pstats.Stats(str(profile)).strip_dirs().sort_stats(
                    "tottime"
                ).print_stats(30)
                return 0
            health_failed = result["max_errors"] > 0 or result["max_warnings"] > 3
            return int(
                health_failed
                or (
                    (args.check_resources or args.soak)
                    and not _resources_within_budget(result, soak=args.soak)
                )
            )


if __name__ == "__main__":
    raise SystemExit(main())
