import shutil
from pathlib import Path

from lens_workspace import diagnose_workspace, scan_workspace

FIXTURE = Path(__file__).resolve().parents[3] / "fixtures/ws_dep_sources"


def test_literal_ros_source_dependencies_and_installed_launch_tags() -> None:
    report = diagnose_workspace(scan_workspace(FIXTURE))
    assert report.issues == ()
    assert [
        (item.code, item.path.removeprefix("missing_sources/"), item.line, item.col)
        for item in report.diagnostics
    ] == [
        ("DEP-003", "launch/observe.launch.py", 1, 1),
        ("DEP-001", "src/inspect_refs.py", 4, 8),
        ("DEP-001", "src/inspect_refs.py", 5, 1),
        ("DEP-001", "src/inspect_refs.py", 6, 1),
        ("DEP-001", "src/observer.hpp", 5, 1),
        ("DEP-001", "src/observer.hpp", 6, 1),
    ]
    assert all(
        item.manifest_path == "missing_sources/package.xml" and not item.repair
        for item in report.diagnostics
    )
    assert report.diagnostics[0].severity == "warning"
    assert "test_depend" in report.diagnostics[0].detail
    assert "tf2_ros_py" in report.diagnostics[1].detail
    assert all(item.severity == "error" for item in report.diagnostics[1:])


def test_ament_resource_install_diagnostic_preserves_conditional_and_dynamic_paths(
    tmp_path: Path,
) -> None:
    package = tmp_path / "declared_sources"
    shutil.copytree(FIXTURE / "declared_sources", package)
    # Keep this fixture focused on install evidence.
    shutil.rmtree(package / "src")
    (package / "config").mkdir()
    (package / "config" / "settings.yaml").write_text("/**: {}\n")
    (package / "urdf").mkdir()
    (package / "urdf" / "robot.urdf").write_text('<robot name="fixture"/>\n')
    cmake = package / "CMakeLists.txt"
    cmake.write_text(
        """install(FILES launch/observe.launch.py DESTINATION share/${PROJECT_NAME}/launch)
if(INSTALL_SETTINGS)
  install(DIRECTORY config/ DESTINATION share/${PROJECT_NAME}/config)
endif()
ament_package()
""",
        encoding="utf-8",
    )
    [finding] = diagnose_workspace(scan_workspace(tmp_path)).diagnostics
    assert (finding.code, finding.severity, finding.line, finding.col) == (
        "DEP-009",
        "warning",
        5,
        1,
    )
    assert "urdf/" in finding.detail

    original = cmake.read_text(encoding="utf-8")
    for source in ("${project_resources}", '"urdf;launch"', r"urdf\ config"):
        cmake.write_text(
            original + f"install(DIRECTORY {source} DESTINATION share/example)\n",
            encoding="utf-8",
        )
        assert diagnose_workspace(scan_workspace(tmp_path)).diagnostics == ()
