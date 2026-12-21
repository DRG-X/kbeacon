from hashlib import sha256
from pathlib import Path

import pytest
from lens_workspace import diagnose_workspace, scan_workspace
from lens_workspace.authoring import PatchSafetyError, apply_preview, preview_changes
from lens_workspace.authoring_scaffold import ScaffoldSpec, render_scaffold


def test_interfaces_scaffold_matches_reviewed_output() -> None:
    files = render_scaffold(ScaffoldSpec("interfaces_pkg", "example_interfaces_pkg"))
    checksum = sha256()
    for path, content in sorted(files.items()):
        checksum.update(path.encode() + b"\x00" + content + b"\x00")
    assert checksum.hexdigest() == (
        "fa53f2dd77d1e69f91952169a9fbef21d5ac652c961674a8663f609f74d34d34"
    )


def test_interfaces_scaffold_exercises_rosidl_diagnostic(tmp_path: Path) -> None:
    files = render_scaffold(ScaffoldSpec("interfaces_pkg", "example_interfaces_pkg"))
    preview = preview_changes(tmp_path, files)
    apply_preview(preview, expected_digest=preview.digest)
    scan = scan_workspace(tmp_path)
    assert {item.name for item in scan.packages} == {"example_interfaces_pkg"}
    assert not scan.issues
    report = diagnose_workspace(scan)
    assert not report.issues
    assert not report.diagnostics

    manifest = tmp_path / "src/example_interfaces_pkg/package.xml"
    manifest.write_text(
        manifest.read_text().replace(
            "  <exec_depend>rosidl_default_runtime</exec_depend>\n", ""
        )
    )
    [finding] = diagnose_workspace(scan_workspace(tmp_path)).diagnostics
    assert finding.code == "DEP-006"
    assert finding.repair == (("exec_depend", "rosidl_default_runtime"),)


def test_interface_package_checks_reserved_build_target() -> None:
    with pytest.raises(PatchSafetyError, match="interface package name"):
        render_scaffold(ScaffoldSpec("interfaces_pkg", "all", node_name="unused"))
