import shutil
from pathlib import Path

import pytest
from lens_workspace import diagnose_workspace, scan_workspace
from lens_workspace.authoring import PatchConflictError, apply_preview, undo_patch
from lens_workspace.dependency_fix import preview_dependency_fix

FIXTURE = Path(__file__).resolve().parents[3] / "fixtures/ws_dep_checks"
CMAKE = "broken_interfaces/CMakeLists.txt"
MANIFEST = "broken_interfaces/package.xml"


@pytest.fixture
def workspace(tmp_path: Path) -> Path:
    return Path(shutil.copytree(FIXTURE, tmp_path / "workspace"))


def test_dependency_fix_preserves_manifest_bytes_and_diagnoses_after_apply(
    workspace: Path,
) -> None:
    manifest = workspace / MANIFEST
    original = manifest.read_bytes().replace(b"\n", b"\r\n")
    # The text inside an XML comment is not a declaration or an insertion anchor.
    original = original.replace(b"  <export>", b"  <!-- <export> -->\r\n  <export>")
    manifest.write_bytes(original)
    insertions = (
        b"  <buildtool_depend>rosidl_default_generators</buildtool_depend>\r\n"
        b"  <exec_depend>rosidl_default_runtime</exec_depend>\r\n"
        b"  <member_of_group>rosidl_interface_packages</member_of_group>\r\n"
    )

    preview = preview_dependency_fix(scan_workspace(workspace), "DEP-006", CMAKE, 6, 1)
    assert manifest.read_bytes() == original
    assert [item.path for item in preview.files] == [MANIFEST]
    token = apply_preview(preview, expected_digest=preview.digest)
    assert manifest.read_bytes() == original.replace(
        b"  <export><", insertions + b"  <export><"
    )
    assert [
        item.line for item in diagnose_workspace(scan_workspace(workspace)).diagnostics
    ] == [4]
    undo_patch(workspace, token)
    assert manifest.read_bytes() == original


def test_fix_digest_requires_original_cmake_evidence(workspace: Path) -> None:
    manifest = workspace / MANIFEST
    original = manifest.read_bytes()
    first = preview_dependency_fix(scan_workspace(workspace), "DEP-004", CMAKE, 4, 1)
    assert "+  <build_depend>healthy_interfaces</build_depend>" in first.diff
    source = workspace / CMAKE
    source.write_bytes(source.read_bytes() + b"\n# New CMake evidence\n")

    with pytest.raises(PatchConflictError, match="CMakeLists.txt"):
        apply_preview(first, expected_digest=first.digest)
    refreshed = preview_dependency_fix(
        scan_workspace(workspace), "DEP-004", CMAKE, 4, 1
    )
    assert first.diff == refreshed.diff and first.digest != refreshed.digest
    with pytest.raises(PatchConflictError, match="digest"):
        apply_preview(refreshed, expected_digest=first.digest)
    assert manifest.read_bytes() == original


def test_fix_refuses_old_interface_manifest_format(workspace: Path) -> None:
    manifest = workspace / MANIFEST
    manifest.write_bytes(manifest.read_bytes().replace(b'format="3"', b'format="2"'))
    scanned = scan_workspace(workspace)
    interface_issue = next(
        item
        for item in diagnose_workspace(scanned).diagnostics
        if item.code == "DEP-006"
    )
    assert not interface_issue.repair
    with pytest.raises(PatchConflictError, match="no current manifest repair"):
        preview_dependency_fix(scanned, "DEP-006", CMAKE, 6, 1)
