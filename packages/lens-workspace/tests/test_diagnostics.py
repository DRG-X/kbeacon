import shutil
from pathlib import Path

from lens_workspace import diagnose_workspace, scan_workspace

FIXTURES = Path(__file__).resolve().parents[3] / "fixtures/ws_dep_checks"


def test_missing_cmake_and_interface_manifest_dependencies() -> None:
    report = diagnose_workspace(scan_workspace(FIXTURES))
    assert not report.issues
    assert [(row.code, row.path, row.line, row.col) for row in report.diagnostics] == [
        ("DEP-004", "broken_interfaces/CMakeLists.txt", 4, 1),
        ("DEP-004", "broken_interfaces/CMakeLists.txt", 5, 1),
        ("DEP-006", "broken_interfaces/CMakeLists.txt", 6, 1),
    ]
    local, generator, manifest = report.diagnostics
    assert "healthy_interfaces" in local.detail
    assert "rosidl_default_generators" in generator.detail
    assert manifest.manifest_path == "broken_interfaces/package.xml"
    assert "rosidl_default_generators" in manifest.detail
    assert "rosidl_default_runtime" in manifest.detail
    assert "rosidl_interface_packages" in manifest.detail
    assert not diagnose_workspace(
        scan_workspace(FIXTURES / "healthy_interfaces")
    ).diagnostics


def test_cmake_checks_skip_comments_strings_control_flow_and_unknown_names(
    tmp_path: Path,
) -> None:
    root = tmp_path / "healthy_interfaces"
    shutil.copytree(FIXTURES / "healthy_interfaces", root)
    path = root / "CMakeLists.txt"
    path.write_text(
        """# find_package(std_msgs REQUIRED)
#[==[
find_package(rclcpp REQUIRED)
]==]
message([=[
find_package(rclcpp REQUIRED)
]=])
message("not a command \\\"find_package(rclcpp REQUIRED)\\\"")
if(BUILD_TESTING AND (NOT DEFINED VAR))
  function(register_test)
    find_package(rclcpp REQUIRED)
  endfunction()
else()
  find_package(rclcpp REQUIRED)
endif()
FetchContent_Declare(sensor_msgs)
find_package(sensor_msgs)
find_package(Boost REQUIRED)
find_package(${lookup_name} REQUIRED)
  Find_Package (
    "geometry_msgs" REQUIRED)
find_package(geometry_msgs REQUIRED)
""",
        encoding="utf-8",
    )
    report = diagnose_workspace(scan_workspace(root))
    assert not report.issues
    (finding,) = report.diagnostics
    assert (finding.line, finding.col) == (20, 3)
    assert "geometry_msgs" in finding.detail


def test_rosidl_skips_group_when_upstream_explicitly_disables_it(
    tmp_path: Path,
) -> None:
    root = tmp_path / "healthy_interfaces"
    shutil.copytree(FIXTURES / "healthy_interfaces", root)
    manifest = root / "package.xml"
    manifest.write_text(
        manifest.read_text().replace(
            "  <member_of_group>rosidl_interface_packages</member_of_group>\n", ""
        ),
        encoding="utf-8",
    )
    path = root / "CMakeLists.txt"
    content = path.read_text()
    for option in ("SKIP_GROUP_MEMBERSHIP_CHECK", "SKIP_INSTALL"):
        path.write_text(
            content.replace('"msg/Signal.msg")', f'"msg/Signal.msg" {option})'),
            encoding="utf-8",
        )
        assert not diagnose_workspace(scan_workspace(root)).diagnostics


def test_unterminated_cmake_reports_partial_evidence_instead_of_findings(
    tmp_path: Path,
) -> None:
    root = tmp_path / "healthy_interfaces"
    shutil.copytree(FIXTURES / "healthy_interfaces", root)
    (root / "CMakeLists.txt").write_text(
        "find_package(rclcpp REQUIRED)\n#[=[", encoding="utf-8"
    )
    report = diagnose_workspace(scan_workspace(root))
    assert not report.diagnostics
    assert [(row.path, row.code) for row in report.issues] == [
        ("CMakeLists.txt", "unsupported_cmake"),
    ]
