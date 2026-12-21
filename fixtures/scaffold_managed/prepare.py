"""Stage generated lifecycle and composition packages after static validation."""

import sys
from pathlib import Path

from lens_workspace import diagnose_workspace, extract_code_graph, scan_workspace
from lens_workspace.authoring import apply_preview, preview_changes
from lens_workspace.authoring_scaffold import ScaffoldSpec, render_scaffold

SPECS = (
    ScaffoldSpec("lifecycle_py", "managed_py", namespace="/fixture", period_ms=120),
    ScaffoldSpec("lifecycle_cpp", "managed_cpp", namespace="/fixture", period_ms=120),
    ScaffoldSpec("composable_cpp", "composed_cpp", namespace="/fixture", period_ms=120),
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
        raise SystemExit("A generated package was not discovered")
    if scan.issues or graph.issues or diagnostics.issues or diagnostics.diagnostics:
        raise SystemExit(
            f"Static verification failed: {scan.issues} {graph.issues} {diagnostics}"
        )
    heartbeat_sources = {
        entity.file.split("/")[1]
        for entity in graph.entities
        if entity.kind == "publisher"
        and entity.resolved_name == "~/status"
        and entity.file.startswith("src/")
    }
    if heartbeat_sources != {spec.package_name for spec in SPECS}:
        raise SystemExit(
            f"Expected a private status publisher in each package: {heartbeat_sources}"
        )
    print(
        "Generated packages passed the installed workspace parsers and diagnostic rules."
    )


if __name__ == "__main__":
    prepare(Path(sys.argv[1]))
