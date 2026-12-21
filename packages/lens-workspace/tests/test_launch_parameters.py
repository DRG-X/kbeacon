import shutil
from pathlib import Path

import pytest
from lens_workspace import diagnose_workspace, scan_workspace

FIXTURE = Path(__file__).resolve().parents[3] / "fixtures" / "ws_launch_params"
PACKAGE = "parameter_launch_fixture"
FAULT = "launch/fault.launch.py"
STALE_SCOPE = "config/stale_scope.yaml"


def findings(root: Path, code: str = "DEP-008"):
    result = diagnose_workspace(scan_workspace(root))
    assert not result.issues
    return [item for item in result.diagnostics if item.code == code]


def test_reports_the_literal_at_the_missing_parameter_reference():
    [finding] = findings(FIXTURE)
    assert finding.path == f"{PACKAGE}/{FAULT}"
    line = (FIXTURE / finding.path).read_text().splitlines()[finding.line - 1]
    assert line[finding.col - 1 :].startswith('"missing.yaml"')
    assert finding.severity == "error"
    assert "config/missing.yaml" in finding.detail


def test_reports_stale_node_name_at_the_yaml_section():
    [finding] = findings(FIXTURE, "DEP-010")
    assert (finding.path, finding.line, finding.col) == (
        f"{PACKAGE}/{STALE_SCOPE}",
        1,
        1,
    )
    assert finding.severity == "warning"
    assert "/lab/parameter_launch_fixture" in finding.detail
    assert "/lab/stale_probe" in finding.detail


@pytest.fixture
def workspace(tmp_path):
    return shutil.copytree(FIXTURE, tmp_path / "fixture")


@pytest.mark.parametrize("key", ["/lab/parameter_launch_fixture", "/**", "/lab/*"])
def test_matching_or_wildcard_node_sections_are_not_flagged(workspace, key):
    config = workspace / PACKAGE / STALE_SCOPE
    config.write_text(config.read_text().replace("/lab/stale_probe", key))
    assert not findings(workspace, "DEP-010")


@pytest.mark.parametrize(
    "keyword",
    [
        'namespace=LaunchConfiguration("ns"),',
        'namespace="/lab", remappings=[("__node", "stale_probe")],',
        'namespace="/lab", condition=IfCondition(enabled),',
    ],
)
def test_unresolved_launch_identity_is_not_flagged(workspace, keyword):
    launch = workspace / PACKAGE / "launch/stale_scope.launch.py"
    launch.write_text(launch.read_text().replace('namespace="/lab",', keyword))
    assert not findings(workspace, "DEP-010")


def test_context_changing_launch_action_is_not_flagged(workspace):
    launch = workspace / PACKAGE / "launch/stale_scope.launch.py"
    launch.write_text(
        launch.read_text()
        .replace("import Node", "import Node, SetRemap")
        .replace(
            "            Node(",
            '            SetRemap("__node", "stale_probe"),\n            Node(',
        )
    )
    assert not findings(workspace, "DEP-010")


def test_existing_file_and_symlink_are_not_reported_missing(workspace):
    config = workspace / PACKAGE / "config"
    missing = config / "missing.yaml"
    missing.touch()
    assert not findings(workspace)
    missing.unlink()
    missing.symlink_to("healthy.yaml")
    assert not findings(workspace)


@pytest.mark.parametrize(
    "command",
    [
        "configure_file(input.yaml config/missing.yaml)",
        "install(FILES override.yaml DESTINATION share/${PROJECT_NAME}/config)",
        "install(DIRECTORY another/config DESTINATION share/${PROJECT_NAME})",
    ],
)
def test_abstains_if_the_cmake_install_layout_can_supply_other_resources(
    workspace, command
):
    cmake = workspace / PACKAGE / "CMakeLists.txt"
    cmake.write_text(
        cmake.read_text().replace("ament_package()", f"{command}\nament_package()")
    )
    assert not findings(workspace)


@pytest.mark.parametrize(
    "replacement",
    [
        ('"missing.yaml"', 'LaunchConfiguration("params")'),
        (
            'FindPackageShare("parameter_launch_fixture")',
            'FindPackageShare("external_fixture")',
        ),
        ('"missing.yaml"', '"../missing.yaml"'),
        (
            "    return LaunchDescription(",
            "    parameters = get_parameters()\n    return LaunchDescription(",
        ),
    ],
)
def test_abstains_on_dynamic_or_external_launch_references(workspace, replacement):
    path = workspace / PACKAGE / FAULT
    source = path.read_text()
    assert replacement[0] in source
    path.write_text(source.replace(*replacement))
    assert not findings(workspace)


@pytest.mark.parametrize(
    ("installed", "has_source", "reports"),
    [
        ('["defaults/missing.yaml"]', True, False),
        ('["defaults/missing.yaml"]', False, True),
        ("[]", True, True),
        ('glob("defaults/*.yaml")', True, False),
        ('glob("defaults/*.yaml")', False, True),
        ('glob(os.path.join("defaults", "*.yaml"))', True, False),
        ('glob(os.path.join("defaults", "*.yaml"))', False, True),
        ('glob(os.path.join("defaults", variable))', False, False),
        ('glob(os.path.join("defaults", "/etc/*.yaml"))', False, False),
        ('glob("defaults/*.yml")', True, True),
        ('glob("defaults/miss?ng.yaml")', True, False),
        ('glob("defaults/miss?ng.yaml")', False, True),
        ('glob("defaults/*.yaml", recursive=True)', False, False),
        ('glob("**/*.yaml")', False, False),
        ('glob("../defaults/*.yaml")', False, False),
        ("glob(dynamic_pattern)", False, False),
        ('glob("defaults/*.yaml") + other_files', False, False),
        ('glob("defaults/*.yml") + glob("defaults/*.yaml")', False, True),
        ('glob("defaults/*.yml") + glob("defaults/*.yaml")', True, False),
        ('glob("defaults/*.yml") + ["defaults/missing.yaml"]', False, True),
        ('["defaults/missing.yaml"] + glob("defaults/*.yml")', True, False),
        ('glob("defaults/*.yml") + ["defaults/extra.yaml"]', True, True),
        ('glob("defaults/[mn]*.yaml")', False, True),
        ('glob("defaults/[mn]*.yaml")', True, False),
        ('glob("defaults/[ab]*.yaml")', True, True),
        ('glob("defaults/[!x]*.yaml")', False, False),
        ('glob("defaults/[x-]*.yaml")', False, False),
        ('glob("defaults/[mn*.yaml")', False, False),
        ('glob("defaults/*.yaml") + glob("backup/*.yaml")', False, False),
        ('glob("defaults/*.yaml") + ("defaults/foo.yaml",)', False, False),
        ('glob("defaults/*.yaml") + glob("**/*.yml", recursive=True)', False, False),
        (" + ".join(["[]"] * 32), False, True),
        (" + ".join(["[]"] * 33), False, False),
        ('["defaults/missing.yaml", "other/missing.yaml"]', True, False),
    ],
)
def test_python_config_install_uses_destination_and_explicit_sources(
    tmp_path: Path, installed: str, has_source: bool, reports: bool
) -> None:
    package = "launch_executable_fixture"
    python_fixture = FIXTURE.with_name("ws_launch_executables") / package
    root = shutil.copytree(python_fixture, tmp_path / package)
    yaml = root / "defaults" / "missing.yaml"
    yaml.parent.mkdir()
    if has_source:
        yaml.write_text("/**:\n  ros__parameters:\n    enabled: true\n")
    setup = root / "setup.py"
    setup.write_text(
        "import os\nfrom glob import glob\n"
        + setup.read_text().replace(
            '        ("share/" + package_name, ["package.xml"]),',
            '        ("share/" + package_name, ["package.xml"]),\n'
            f'        ("share/" + package_name + "/config", {installed}),',
        )
    )
    if "os.path.join" in installed:
        setup.write_text(
            setup.read_text().replace(
                '"share/" + package_name + "/config"',
                'os.path.join("share", package_name, "config")',
            )
        )
    source = (FIXTURE / PACKAGE / FAULT).read_text()
    launch = root / FAULT
    source = source.replace(PACKAGE, package)
    launch.write_text(source.replace('executable="probe"', 'executable="installed"'))

    observed = findings(tmp_path)
    assert bool(observed) is reports
    if reports:
        [finding] = observed
        line = launch.read_text().splitlines()[finding.line - 1]
        assert line[finding.col - 1 :].startswith('"missing.yaml"')
        assert finding.path == f"{package}/{FAULT}"
        assert "Python config install" in finding.detail
        assert f"share/{package}/config/missing.yaml" in finding.detail
