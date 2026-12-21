"""Stage only reviewed scaffold output and check the available static rules."""

import sys
from pathlib import Path

from lens_workspace import diagnose_workspace, extract_code_graph, scan_workspace
from lens_workspace.authoring import apply_preview, preview_changes
from lens_workspace.authoring_scaffold import ScaffoldSpec, render_scaffold


def main(stage: Path) -> None:
    for directory, specs in (
        (
            "overlay",
            (
                ScaffoldSpec(
                    "node_py", "scaffold_py", namespace="/scaffold", period_ms=250
                ),
                ScaffoldSpec(
                    "node_cpp", "scaffold_cpp", namespace="/scaffold", period_ms=250
                ),
            ),
        ),
        (
            "fragments",
            (
                ScaffoldSpec("launch_py", "scaffold_py", namespace="/launch_fragment"),
                ScaffoldSpec(
                    "params_yaml",
                    "scaffold_cpp",
                    namespace="/params_fragment",
                    period_ms=210,
                ),
            ),
        ),
    ):
        workspace = stage / directory
        workspace.mkdir()
        files = {
            path: content
            for spec in specs
            for path, content in render_scaffold(spec).items()
        }
        preview = preview_changes(workspace, files)
        apply_preview(preview, expected_digest=preview.digest)

    scan = scan_workspace(stage / "overlay")
    static = diagnose_workspace(scan)
    graph = extract_code_graph(scan)
    if {package.name for package in scan.packages} != {"scaffold_py", "scaffold_cpp"}:
        raise SystemExit("The fixture must contain both generated packages")
    if scan.issues or static.issues or static.diagnostics or graph.issues:
        raise SystemExit(
            f"Scaffold static check failed: {scan.issues} {static} {graph.issues}"
        )
    print(
        "Scaffold static checks passed (manifests, source parsing, DEP-004, DEP-006)."
    )


if __name__ == "__main__":
    main(Path(sys.argv[1]))
