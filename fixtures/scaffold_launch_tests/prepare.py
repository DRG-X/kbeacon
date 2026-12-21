"""Preview and apply two standalone launch-test fragments in a scratch overlay."""

import sys
from pathlib import Path

from lens_workspace import diagnose_workspace, extract_code_graph, scan_workspace
from lens_workspace.authoring import apply_preview, preview_changes
from lens_workspace.authoring_scaffold import ScaffoldSpec, render_scaffold


def main(stage: Path) -> None:
    workspace = stage / "overlay"
    workspace.mkdir()
    files = {
        path: content
        for spec in (
            ScaffoldSpec("node_py", "launch_sample_py", node_name="pulse_py"),
            ScaffoldSpec("node_cpp", "launch_sample_cpp", node_name="pulse_cpp"),
            ScaffoldSpec(
                "launch_test",
                "launch_sample_py",
                node_name="pulse_py",
                namespace="/test",
            ),
            ScaffoldSpec("launch_test", "launch_sample_cpp", node_name="pulse_cpp"),
        )
        for path, content in render_scaffold(spec).items()
    }
    for package in ("launch_sample_py", "launch_sample_cpp"):
        manifest = f"src/{package}/package.xml"
        dependencies = (
            b"  <test_depend>launch_testing</test_depend>\n"
            b"  <test_depend>launch_testing_ros</test_depend>\n"
        )
        if package.endswith("_cpp"):
            dependencies += (
                b"  <test_depend>python3-pytest</test_depend>\n"
                b"  <test_depend>rclpy</test_depend>\n"
            )
        files[manifest] = files[manifest].replace(
            b"  <export>\n", dependencies + b"  <export>\n"
        )
    preview = preview_changes(workspace, files)
    apply_preview(preview, expected_digest=preview.digest)

    scan = scan_workspace(workspace)
    diagnostics = diagnose_workspace(scan)
    graph = extract_code_graph(scan)
    if {package.name for package in scan.packages} != {
        "launch_sample_py",
        "launch_sample_cpp",
    }:
        raise SystemExit("The fixture must contain both generated packages")
    if scan.issues or diagnostics.issues or diagnostics.diagnostics or graph.issues:
        raise SystemExit(
            f"Launch test static checks failed: {scan.issues} {diagnostics} {graph.issues}"
        )
    print("Launch test static checks passed (source parsing, DEP, CONC).")

    negative = stage / "negative"
    negative.mkdir()
    control = render_scaffold(
        ScaffoldSpec("launch_test", "launch_sample_py", node_name="absent")
    )
    preview = preview_changes(negative, control)
    apply_preview(preview, expected_digest=preview.digest)


if __name__ == "__main__":
    main(Path(sys.argv[1]))
