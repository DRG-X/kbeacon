"""Compare generated source declarations with the fixture's observed ROS nodes."""

import json
import re
import sys
from pathlib import Path

from lens_core.models import Snapshot
from lens_workspace import compare_runtime, extract_code_graph, scan_workspace

EXPECTED = {
    "managed": {"/fixture/managed_py", "/fixture/managed_cpp", "/fixture/composed_cpp"},
    "services": {
        "/one/ready_server_py",
        "/one/ready_client_cpp",
        "/two/ready_server_cpp",
        "/two/ready_client_py",
    },
    "actions": {
        "/one/fib_server_py",
        "/one/fib_client_cpp",
        "/two/fib_server_cpp",
        "/two/fib_client_py",
    },
}
HELPERS = {
    "managed": {"/fixture/composed_cpp_container"},
    "services": set(),
    "actions": {"/fixture_action_probe"},
}


def verify(suite: str, workspace: Path, capture: Path) -> None:
    observed = Snapshot.model_validate_json(capture.read_bytes())
    result = compare_runtime(extract_code_graph(scan_workspace(workspace)), observed)
    matched = {item.runtime_fqn for item in result.matches}
    if matched != EXPECTED[suite] or any(
        item.method != "name" or item.score != 1 for item in result.matches
    ):
        raise RuntimeError(f"Unexpected source-to-runtime matches: {result.matches}")
    if result.code_only or result.mismatches:
        raise RuntimeError(
            f"Unexpected differences: code-only {result.code_only}, {result.mismatches}"
        )
    runtime_only = {
        name
        for name in result.runtime_only
        if not re.fullmatch(r"/launch_ros_[0-9]+", name)
    }
    if runtime_only != HELPERS[suite]:
        raise RuntimeError(f"Unexpected runtime-only nodes: {result.runtime_only}")
    print(
        json.dumps(
            {
                "suite": suite,
                "distro": observed.ros_distro,
                "matched_nodes": sorted(matched),
                "runtime_only": result.runtime_only,
            }
        )
    )


if __name__ == "__main__":
    verify(sys.argv[1], Path(sys.argv[2]), Path(sys.argv[3]))
