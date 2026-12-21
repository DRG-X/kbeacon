"""Generate four service packages and verify their manifest and code graph."""

import sys
from pathlib import Path

from lens_workspace import diagnose_workspace, extract_code_graph, scan_workspace
from lens_workspace.authoring import apply_preview, preview_changes
from lens_workspace.authoring_scaffold import ScaffoldSpec, render_scaffold

SPECS = (
    ScaffoldSpec("service_server", "ready_server_py", namespace="/one"),
    ScaffoldSpec(
        "service_client", "ready_client_cpp", namespace="/one", language="cpp"
    ),
    ScaffoldSpec(
        "service_server", "ready_server_cpp", namespace="/two", language="cpp"
    ),
    ScaffoldSpec("service_client", "ready_client_py", namespace="/two"),
)


def prepare(workspace: Path) -> None:
    workspace.mkdir()
    files = {
        path: content
        for spec in SPECS
        for path, content in render_scaffold(spec).items()
    }
    preview = preview_changes(workspace, files)
    apply_preview(preview, expected_digest=preview.digest)
    scan = scan_workspace(workspace)
    graph = extract_code_graph(scan)
    diagnostics = diagnose_workspace(scan)
    if {package.name for package in scan.packages} != {
        spec.package_name for spec in SPECS
    }:
        raise SystemExit("The service workspace must contain all four packages")
    if scan.issues or graph.issues or diagnostics.issues or diagnostics.diagnostics:
        raise SystemExit(
            f"Static verification failed: {scan.issues} {graph.issues} {diagnostics}"
        )
    expected = {
        (
            spec.package_name,
            "service" if spec.template == "service_server" else "client",
        )
        for spec in SPECS
    }
    actual = {
        (entity.file.split("/")[1], entity.kind)
        for entity in graph.entities
        if entity.resolved_name == "ready" and entity.msg_type == "std_srvs/srv/Trigger"
    }
    if actual != expected:
        raise SystemExit(f"Expected {expected} in the static graph, got {actual}")
    print("Four generated service packages passed the DEP, CONC and code graph checks.")


if __name__ == "__main__":
    prepare(Path(sys.argv[1]))
