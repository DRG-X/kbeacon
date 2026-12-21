"""Join existing parameter and timer fixtures to their actual ROS graph nodes."""

import importlib.util
import socket
from contextlib import ExitStack
from pathlib import Path
from time import monotonic, sleep

import rclpy
from lens_agent.observer import ObserverNode
from lens_agent.snapshot import capture_graph
from lens_workspace import compare_runtime, extract_code_graph, scan_workspace

FIXTURES = Path(__file__).resolve().parents[1]
APPLICATIONS = (
    (
        "ws_param_batches",
        "batch_probe/source.py",
        "BatchProbe",
        "/lab/batch_probe",
        (),
        None,
    ),
    (
        "ws_param_names",
        "name_probe/source.py",
        "NameProbe",
        "/lab/name_probe",
        (),
        None,
    ),
    (
        "ws_param_types",
        "parameter_probe/parameter_probe/probe.py",
        "ParameterProbe",
        "/lab/parameter_probe",
        (),
        None,
    ),
    (
        "ws_timer_rate",
        "timer_rate_probe/speaker.py",
        "TimerRateProbe",
        "/lab/timer_rate_probe",
        (0.0,),
        "/lab/timer_rate",
    ),
)


def load_fixture(path: Path, factory: str):
    spec = importlib.util.spec_from_file_location(f"roslens_fixture_{factory}", path)
    assert spec is not None and spec.loader is not None, path
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return getattr(module, factory)


def check_applications() -> None:
    if {name for _, name in socket.if_nameindex()} != {"lo"}:
        raise SystemExit("Run the workspace join check with loopback-only networking")
    for fixture, source, factory, name, args, expected_topic in APPLICATIONS:
        workspace = FIXTURES / fixture
        package, anchor = source.split("/", 1)
        graph = extract_code_graph(scan_workspace(workspace / package))
        with ExitStack() as stack:
            rclpy.init(args=[])
            stack.callback(rclpy.try_shutdown)
            node = load_fixture(workspace / source, factory)(*args)
            stack.callback(node.destroy_node)
            observer = ObserverNode(node.context)
            stack.callback(observer.destroy_node)
            deadline = monotonic() + 5
            while monotonic() < deadline:
                capture = capture_graph(observer, fixture)
                observed = next(
                    (item for item in capture.nodes if item.fqn == name), None
                )
                if observed is not None and (
                    expected_topic is None
                    or any(
                        endpoint.topic == expected_topic
                        for endpoint in observed.endpoints
                    )
                ):
                    break
                sleep(0.1)
            else:
                raise AssertionError(
                    f"ROS did not discover {name} and its expected endpoint"
                )
            result = compare_runtime(graph, capture)
            assert len(result.matches) == 1, result
            [match] = result.matches
            assert (match.runtime_fqn, match.method, match.score, match.code.file) == (
                name,
                "name",
                1.0,
                anchor,
            ), result
            assert not (
                result.code_only
                or result.runtime_only
                or result.mismatches
                or result.ambiguities
            ), result
            if fixture == "ws_param_batches":
                # The root also includes the Humble test driver with the same node name.
                with_harness = extract_code_graph(scan_workspace(workspace))
                ambiguous = compare_runtime(with_harness, capture)
                assert not ambiguous.matches, ambiguous
                assert {row.code.file for row in ambiguous.ambiguities} == {
                    source,
                    "verify.py",
                }, ambiguous
                assert all(row.runtime_fqns == (name,) for row in ambiguous.ambiguities)
            print(
                f"{capture.rmw}: {fixture} matched {name} at {source}:{match.code.line}"
            )


if __name__ == "__main__":
    check_applications()
