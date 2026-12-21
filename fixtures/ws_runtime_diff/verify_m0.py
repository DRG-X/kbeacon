"""Match the base ROS fault workspaces to both real middleware captures."""

import sys
from pathlib import Path

from lens_core.models import Snapshot
from lens_workspace import compare_runtime, extract_code_graph, scan_workspace

EXPECTED = {
    "qos_001": {"/fixture_qos_publisher", "/fixture_qos_subscriber"},
    "graph_001": {"/fixture_unmatched_subscriber"},
    "tf_003": {"/fixture_stale_broadcaster"},
}
WORKSPACES = Path(__file__).resolve().parents[1] / "ws_faults"


def verify(scenario: str, capture: Path) -> None:
    workspace = WORKSPACES / scenario.upper().replace("_", "-")
    observed = Snapshot.model_validate_json(capture.read_bytes())
    graph = extract_code_graph(scan_workspace(workspace))
    result = compare_runtime(graph, observed)
    assert {match.runtime_fqn for match in result.matches} == EXPECTED[scenario], result
    assert all(match.method == "name" and match.score == 1 for match in result.matches)
    assert not (result.code_only or result.runtime_only or result.mismatches), result
    print(
        f"{observed.ros_distro} {observed.rmw}: {scenario} matched its running C++ nodes"
    )


if __name__ == "__main__":
    captures = Path(sys.argv[1]) / sys.argv[2]
    for middleware in ("fastrtps", "cyclonedds"):
        for source in EXPECTED:
            verify(source, captures / middleware / f"{source}.json")
