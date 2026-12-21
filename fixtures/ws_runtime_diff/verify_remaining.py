"""Check joins against the original C++, launch and QoS fixture applications."""

import os
import signal
import socket
import subprocess
import sys
from collections.abc import Iterator, Sequence
from contextlib import ExitStack, contextmanager, suppress
from pathlib import Path
from tempfile import TemporaryFile
from time import monotonic, sleep

import rclpy
from ament_index_python.packages import get_package_prefix
from lens_agent.observer import ObserverNode
from lens_agent.snapshot import capture_graph
from lens_core.models import Snapshot
from lens_workspace import compare_runtime, extract_code_graph, scan_workspace
from lens_workspace.launch_graph import extract_launch_graph
from lens_workspace.launch_sources import resolve_launch_sources
from rclpy.context import Context
from verify_applications import FIXTURES, load_fixture


@contextmanager
def running(command: Sequence[str], *, hold_for_graph: bool = False) -> Iterator[None]:
    env = dict(os.environ)
    if hold_for_graph:
        env["ROSLENS_WORKSPACE_JOIN_FIXTURE"] = "1"
    with (
        TemporaryFile(mode="w+") as output,
        subprocess.Popen(
            command, env=env, stdout=output, stderr=output, start_new_session=True
        ) as process,
    ):
        try:
            yield
            assert process.poll() is None, f"{command} exited during graph observation"
        except Exception:
            output.seek(0)
            print(output.read(), file=sys.stderr)
            raise
        finally:
            if process.poll() is None:
                process.send_signal(signal.SIGINT)
                try:
                    process.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    with suppress(ProcessLookupError):
                        os.killpg(process.pid, signal.SIGKILL)
                    process.wait(timeout=5)


def observe(
    source: str,
    names: set[str],
    endpoints: tuple[tuple[str, str, str], ...] = (),
) -> Snapshot:
    with ExitStack() as stack:
        context = Context()
        rclpy.init(args=[], context=context)
        stack.callback(context.try_shutdown)
        observer = ObserverNode(context)
        stack.callback(observer.destroy_node)
        deadline = monotonic() + 8
        while monotonic() < deadline:
            snapshot = capture_graph(observer, source)
            observed_names = {node.fqn for node in snapshot.nodes}
            observed_endpoints = {
                (node.fqn, endpoint.kind, endpoint.topic)
                for node in snapshot.nodes
                for endpoint in node.endpoints
            }
            if names == observed_names and set(endpoints).issubset(observed_endpoints):
                return snapshot
            sleep(0.1)
    raise AssertionError(
        f"{source} did not expose {names} and {endpoints}. "
        f"Last graph showed {observed_names} and {observed_endpoints}."
    )


def check_join(
    workspace: Path,
    snapshot: Snapshot,
    anchors: dict[str, tuple[str, int]],
    *,
    code_only: tuple[str, ...] = (),
    runtime_only: tuple[str, ...] = (),
) -> None:
    scan = scan_workspace(workspace)
    result = compare_runtime(
        extract_code_graph(scan), snapshot, launch_sources=resolve_launch_sources(scan)
    )
    assert len(result.matches) == len(anchors), result
    assert {
        item.runtime_fqn: (item.code.file, item.code.line) for item in result.matches
    } == anchors, result
    assert all(item.method == "name" and item.score == 1 for item in result.matches)
    assert tuple(sorted(item.name for item in result.code_only)) == code_only, result
    assert result.runtime_only == runtime_only, result
    assert not result.mismatches and not result.ambiguities, result
    evidence = ", ".join(
        f"{fqn} at {path}:{line}" for fqn, (path, line) in anchors.items()
    )
    print(
        f"{snapshot.rmw}: {snapshot.source_id} "
        f"source matches [{evidence}], code-only {code_only}, runtime-only {runtime_only}"
    )


def binary(package: str, executable: str) -> str:
    return str(Path(get_package_prefix(package)) / "lib" / package / executable)


def check_concurrency() -> None:
    workspace = FIXTURES / "ws_concurrency"
    with ExitStack() as stack:
        rclpy.init(args=[])
        stack.callback(rclpy.try_shutdown)
        python = load_fixture(
            workspace / "healthy_callbacks/healthy_cases.py", "HealthyCases"
        )()
        stack.callback(python.destroy_node)
        stack.enter_context(running([binary("healthy_cpp", "callbacks")]))
        snapshot = observe(
            workspace.name,
            {"/healthy_cases", "/healthy_cpp"},
            (
                ("/healthy_cases", "pub", "/output"),
                ("/healthy_cases", "sub", "/input"),
                ("/healthy_cpp", "pub", "/output"),
            ),
        )
        check_join(
            workspace,
            snapshot,
            {
                "/healthy_cases": ("healthy_callbacks/healthy_cases.py", 16),
                "/healthy_cpp": ("healthy_cpp/cases.cpp", 15),
            },
            code_only=("fault_cases", "faulty_cpp"),
        )


def check_cmake() -> None:
    workspace = FIXTURES / "ws_launch_cmake"
    with running([binary("cmake_launch_fixture", "available")], hold_for_graph=True):
        snapshot = observe(workspace.name, {"/cmake_launch_fixture"})
        check_join(
            workspace,
            snapshot,
            {"/cmake_launch_fixture": ("cmake_launch_fixture/src/main.cpp", 8)},
        )

    workspace = FIXTURES / "ws_launch_params"
    with running(
        ["ros2", "launch", "parameter_launch_fixture", "healthy.launch.py"],
        hold_for_graph=True,
    ):
        snapshot = observe(workspace.name, {"/parameter_launch_fixture"})
        check_join(
            workspace,
            snapshot,
            {
                "/parameter_launch_fixture": (
                    "parameter_launch_fixture/src/probe.cpp",
                    8,
                )
            },
        )


def check_external_packages() -> None:
    workspace = FIXTURES / "ws_healthy"
    with (
        running([binary("demo_nodes_cpp", "talker")]),
        running([binary("demo_nodes_cpp", "listener")]),
    ):
        names = ("/listener", "/talker")
        snapshot = observe(
            workspace.name,
            set(names),
            (("/listener", "sub", "/chatter"), ("/talker", "pub", "/chatter")),
        )
        check_join(workspace, snapshot, {}, runtime_only=names)


def check_external_launch() -> None:
    for root, file, anchor_line in (
        ("ws_launch_graph/launch_graph_probe", "talker.launch.py", 9),
        ("ws_launch_xml", "talker.launch.xml", 2),
        ("ws_launch_yaml", "talker.launch.yaml", 2),
    ):
        workspace = FIXTURES / root
        launch = workspace / "launch" / file
        scan = scan_workspace(workspace)
        [action] = extract_launch_graph(scan).nodes
        assert (
            action.path,
            action.line,
            action.fqn,
            action.remappings,
        ) == (
            f"launch/{file}",
            anchor_line,
            "/lab/stream",
            (("chatter", "telemetry"),),
        ), action
        assert not resolve_launch_sources(scan)
        with running(["ros2", "launch", str(launch)]):
            snapshot = observe(
                file, {"/lab/stream"}, (("/lab/stream", "pub", "/lab/telemetry"),)
            )
            check_join(workspace, snapshot, {}, runtime_only=("/lab/stream",))


def check_qos_advisor() -> None:
    workspace = FIXTURES / "ws_qos_advisor"
    capture = subprocess.run(
        [sys.executable, str(workspace / "capture.py"), "reliable"],
        check=True,
        stdout=subprocess.PIPE,
        timeout=20,
    )
    snapshot = Snapshot.model_validate_json(capture.stdout)
    anchors = {"/lab/reader": ("reader.py", 12), "/writer": ("capture.py", 50)}
    check_join(workspace, snapshot, anchors)


def check_metadata_workspaces() -> None:
    snapshot = observe("metadata workspaces", set())
    names = (
        "ws_api_deprecation",
        "ws_build_log",
        "ws_dep_checks",
        "ws_dep_sources",
        "ws_launch_executables",
        "ws_rosdep",
    )
    for name in names:
        workspace = FIXTURES / name
        result = compare_runtime(
            extract_code_graph(scan_workspace(workspace)), snapshot
        )
        assert not (
            result.code_only
            or result.matches
            or result.runtime_only
            or result.mismatches
            or result.ambiguities
        ), (name, result)
    print(f"{snapshot.rmw}: no node declarations or graph diff in {', '.join(names)}")


if __name__ == "__main__":
    if {name for _, name in socket.if_nameindex()} != {"lo"}:
        raise SystemExit("Run the workspace join check with loopback-only networking")
    check_concurrency()
    check_cmake()
    check_external_packages()
    check_external_launch()
    check_qos_advisor()
    check_metadata_workspaces()
