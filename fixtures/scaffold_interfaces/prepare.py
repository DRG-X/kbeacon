"""Write the reviewed interface scaffold into an isolated overlay."""

import sys
from pathlib import Path

from lens_workspace import diagnose_workspace, scan_workspace
from lens_workspace.authoring import apply_preview, preview_changes
from lens_workspace.authoring_scaffold import ScaffoldSpec, render_scaffold


def prepare(workspace: Path) -> None:
    workspace.mkdir()
    files = render_scaffold(ScaffoldSpec("interfaces_pkg", "scaffold_interfaces"))
    preview = preview_changes(workspace, files)
    apply_preview(preview, expected_digest=preview.digest)
    scan = scan_workspace(workspace)
    diagnostics = diagnose_workspace(scan)
    if (
        {package.name for package in scan.packages} != {"scaffold_interfaces"}
        or scan.issues
        or diagnostics.issues
        or diagnostics.diagnostics
    ):
        raise SystemExit(
            f"Interface scaffold static checks failed: {scan.issues} {diagnostics}"
        )
    print("Scaffold manifest, source parsing, DEP and CONC checks passed.")


if __name__ == "__main__":
    prepare(Path(sys.argv[1]))
