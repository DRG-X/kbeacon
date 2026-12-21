import shutil
from pathlib import Path

import pytest
from lens_workspace import diagnose_workspace, scan_workspace
from lens_workspace.launch_sources import resolve_launch_sources

FIXTURE = Path(__file__).resolve().parents[3] / "fixtures/ws_launch_executables"
PACKAGE = "launch_executable_fixture"
CMAKE_FIXTURE = FIXTURE.with_name("ws_launch_cmake")
CMAKE_PACKAGE = "cmake_launch_fixture"


def test_literal_launch_executable_missing_from_explicit_setup_list() -> None:
    report = diagnose_workspace(scan_workspace(FIXTURE))
    assert report.issues == ()
    [finding] = report.diagnostics
    assert (finding.code, finding.path, finding.line, finding.col) == (
        "DEP-007",
        f"{PACKAGE}/launch/missing.launch.py",
        10,
        28,
    )
    assert f"{PACKAGE}/setup.py" in finding.detail
    assert "missing_entry" in finding.detail
    assert finding.repair == ()


@pytest.mark.parametrize(("format_", "line", "col"), [("xml", 3, 16), ("yaml", 4, 13)])
@pytest.mark.parametrize("build", ["python", "cmake"])
def test_frontend_launch_requires_an_installed_package_executable(
    tmp_path: Path, format_: str, line: int, col: int, build: str
) -> None:
    package = PACKAGE if build == "python" else CMAKE_PACKAGE
    root = FIXTURE if build == "python" else CMAKE_FIXTURE
    shutil.copytree(root / package, tmp_path / package)
    for variant in ("available", "missing"):
        name = f"{variant}.launch.{format_}"
        content = (FIXTURE / "frontends" / name).read_text()
        if build == "cmake":
            content = (
                content.replace(PACKAGE, package)
                .replace("missing_entry", "missing")
                .replace("installed", "available")
            )
        (tmp_path / package / "launch" / name).write_text(content, encoding="utf-8")

    report = diagnose_workspace(scan_workspace(tmp_path))
    assert not report.issues
    [finding] = [
        item
        for item in report.diagnostics
        if item.code == "DEP-007" and item.path.endswith(f".{format_}")
    ]
    assert (finding.path, finding.line, finding.col) == (
        f"{package}/launch/missing.launch.{format_}",
        line,
        col,
    )
    assert (
        f"{package}/{'setup.py' if build == 'python' else 'CMakeLists.txt'}"
        in finding.detail
    )
    assert (finding.severity, finding.repair) == ("error", ())


def test_xml_executable_position_counts_characters_before_the_node(
    tmp_path: Path,
) -> None:
    root = tmp_path / PACKAGE
    shutil.copytree(FIXTURE / PACKAGE, root)
    content = (
        '<launch><!-- café --><node exec="missing_entry" '
        f'pkg="{PACKAGE}"/></launch>\r\n'
    )
    launch = root / "launch" / "single_line.launch.xml"
    launch.write_bytes(content.encode("utf-8"))

    [finding] = [
        item
        for item in diagnose_workspace(scan_workspace(tmp_path)).diagnostics
        if item.path.endswith("/single_line.launch.xml")
    ]
    assert (finding.code, finding.line, finding.col) == (
        "DEP-007",
        1,
        content.index('"missing_entry"') + 1,
    )


@pytest.mark.parametrize(
    ("format_", "content"),
    [
        (
            "xml",
            '<launch><node pkg="launch_executable_fixture" exec="$(var target)"/></launch>',
        ),
        (
            "xml",
            '<launch><node pkg="outside_workspace" exec="missing_entry"/></launch>',
        ),
        (
            "xml",
            '<launch><node pkg="launch_executable_fixture" exec="missing_entry" if="false"/></launch>',
        ),
        (
            "xml",
            '<!DOCTYPE launch [<!ENTITY action "missing_entry">]>'
            '<launch><node pkg="launch_executable_fixture" exec="&action;"/></launch>',
        ),
        (
            "yaml",
            "launch:\n  - node:\n      pkg: launch_executable_fixture\n"
            '      exec: "$(var target)"\n',
        ),
        (
            "yaml",
            "launch:\n  - node:\n      pkg: outside_workspace\n      exec: missing_entry\n",
        ),
        (
            "yaml",
            "launch:\n  - node:\n      pkg: launch_executable_fixture\n"
            "      exec: missing_entry\n      unless: true\n",
        ),
        (
            "yaml",
            "launch:\n  - node:\n      pkg: launch_executable_fixture\n"
            "      exec: &name missing_entry\n",
        ),
    ],
)
def test_unresolved_frontend_executables_do_not_report_missing(
    tmp_path: Path, format_: str, content: str
) -> None:
    root = tmp_path / PACKAGE
    shutil.copytree(FIXTURE / PACKAGE, root)
    name = f"unknown.launch.{format_}"
    (root / "launch" / name).write_text(content, encoding="utf-8")
    report = diagnose_workspace(scan_workspace(tmp_path))
    assert not any(
        item.code == "DEP-007" and item.path.endswith(name)
        for item in report.diagnostics
    )


@pytest.mark.parametrize(
    "variant", ["dynamic", "publish_data", "setup_config", "pyproject", "duplicate"]
)
def test_unknown_executable_metadata_does_not_imply_missing_executable(
    tmp_path: Path, variant: str
) -> None:
    root = tmp_path / PACKAGE
    shutil.copytree(FIXTURE / PACKAGE, root)
    if variant == "dynamic":
        path = root / "setup.py"
        path.write_text(
            path.read_text().replace(
                '"console_scripts": [', '"console_scripts": entries + ['
            ),
            encoding="utf-8",
        )
    elif variant == "publish_data":
        path = root / "setup.py"
        path.write_text(
            path.read_text().replace(
                '"share/" + package_name + "/launch"', '"lib/" + package_name'
            ),
            encoding="utf-8",
        )
    elif variant == "setup_config":
        (root / "setup.cfg").write_text(
            "[options.entry_points]\nconsole_scripts =\n    missing_entry = fixture:main\n",
            encoding="utf-8",
        )
    elif variant == "pyproject":
        (root / "pyproject.toml").write_text(
            '[project.scripts]\nmissing_entry = "fixture:main"\n', encoding="utf-8"
        )
    else:
        shutil.copytree(root, tmp_path / "duplicate")
    assert diagnose_workspace(scan_workspace(tmp_path)).diagnostics == ()


def test_python_resource_diagnostic_flags_partial_literal_install(
    tmp_path: Path,
) -> None:
    root = tmp_path / PACKAGE
    shutil.copytree(FIXTURE / PACKAGE, root)
    source = root / "launch/extra.launch.py"
    source.write_text(
        "from launch import LaunchDescription\n\n"
        "def generate_launch_description():\n    return LaunchDescription([])\n",
        encoding="utf-8",
    )

    def findings():
        return [
            item
            for item in diagnose_workspace(scan_workspace(tmp_path)).diagnostics
            if item.code == "DEP-009"
        ]

    [finding] = findings()
    assert (finding.path, finding.line, finding.col) == (f"{PACKAGE}/setup.py", 9, 16)
    assert "launch/extra.launch.py" in finding.detail
    assert finding.severity == "warning"
    setup = root / "setup.py"
    original = setup.read_text()
    setup.write_text(
        "from glob import glob\n"
        + original.replace(
            '["launch/available.launch.py", "launch/missing.launch.py"]',
            'glob("launch/*.launch.py")',
        ),
        encoding="utf-8",
    )
    assert not findings()
    setup.write_text(
        setup.read_text().replace(
            'glob("launch/*.launch.py")',
            "glob(launch_pattern)",
        ),
        encoding="utf-8",
    )
    assert not findings()


def test_python_resource_diagnostic_flags_missing_data_files(tmp_path: Path) -> None:
    root = tmp_path / PACKAGE
    shutil.copytree(FIXTURE / PACKAGE, root)
    setup = root / "setup.py"
    before, _, tail = setup.read_text(encoding="utf-8").partition("    data_files=")
    _, _, after = tail.partition("    entry_points=")
    setup.write_text(before + "    entry_points=" + after, encoding="utf-8")

    def findings():
        return [
            item
            for item in diagnose_workspace(scan_workspace(tmp_path)).diagnostics
            if item.code == "DEP-009"
        ]

    [finding] = findings()
    assert (finding.path, finding.line, finding.col) == (f"{PACKAGE}/setup.py", 6, 10)
    assert "launch/available.launch.py" in finding.detail
    assert finding.severity == "warning"

    with (root / "setup.cfg").open("a", encoding="utf-8") as config:
        config.write(
            f"\n[options.data_files]\nshare/{PACKAGE}/launch = launch/*.launch.py\n"
        )
    assert not findings()


def test_locally_rebound_launch_constructor_is_skipped(tmp_path: Path) -> None:
    root = tmp_path / PACKAGE
    shutil.copytree(FIXTURE / PACKAGE, root)
    path = root / "launch/missing.launch.py"
    path.write_text(
        path.read_text().replace(
            "def generate_launch_description():",
            "def generate_launch_description(LaunchNode):",
        ),
        encoding="utf-8",
    )
    assert diagnose_workspace(scan_workspace(tmp_path)).diagnostics == ()


@pytest.fixture
def declarative_package(tmp_path: Path) -> Path:
    root = tmp_path / PACKAGE
    shutil.copytree(FIXTURE / PACKAGE, root)
    setup = root / "setup.py"
    source, _, _ = setup.read_text().partition("    entry_points=")
    setup.write_text(source + ")\n", encoding="utf-8")
    config = root / "setup.cfg"
    config.write_text(
        config.read_text()
        + "\n[options.entry_points]\nconsole_scripts =\n"
        + f"    installed = {PACKAGE}.command:main\n",
        encoding="utf-8",
    )
    return root


def test_declarative_console_scripts_supply_diagnosis_and_launch_source(
    declarative_package: Path,
) -> None:
    launch = declarative_package / "launch/available.launch.py"
    launch.write_text(
        launch.read_text().replace(
            'executable="installed"',
            'executable="installed", name="configured", namespace="/"',
        ),
        encoding="utf-8",
    )
    scanned = scan_workspace(declarative_package.parent)
    [finding] = diagnose_workspace(scanned).diagnostics
    assert (finding.code, finding.path, finding.line, finding.col) == (
        "DEP-007",
        f"{PACKAGE}/launch/missing.launch.py",
        10,
        28,
    )
    assert f"{PACKAGE}/setup.cfg" in finding.detail
    [source] = resolve_launch_sources(scanned)
    assert source.node.fqn == "/configured"
    assert source.source_file == f"{PACKAGE}/{PACKAGE}/command.py"


@pytest.mark.parametrize("variant", ["file", "gui", "legacy_scripts"])
def test_declarative_executable_ambiguity_is_left_unresolved(
    declarative_package: Path, variant: str
) -> None:
    config = declarative_package / "setup.cfg"
    original = config.read_text()
    if variant == "file":
        body = original.replace(
            f"console_scripts =\n    installed = {PACKAGE}.command:main",
            "console_scripts = file: executables.txt",
        )
    elif variant == "gui":
        body = original + f"gui_scripts =\n    missing_entry = {PACKAGE}.command:main\n"
    else:
        body = original + "\n[options]\nscripts = missing_entry\n"
    config.write_text(body, encoding="utf-8")
    assert not diagnose_workspace(
        scan_workspace(declarative_package.parent)
    ).diagnostics


def test_cmake_executable_must_be_installed_to_ros_libexec() -> None:
    report = diagnose_workspace(scan_workspace(CMAKE_FIXTURE))
    assert report.issues == ()
    [finding] = report.diagnostics
    assert (finding.code, finding.path, finding.line, finding.col) == (
        "DEP-007",
        f"{CMAKE_PACKAGE}/launch/build.launch.py",
        10,
        61,
    )
    assert "'missing'" in finding.detail
    assert f"{CMAKE_PACKAGE}/CMakeLists.txt" in finding.detail
    assert "lib/cmake_launch_fixture" in finding.detail
    assert finding.repair == ()


def test_cmake_target_install_clears_the_finding(tmp_path: Path) -> None:
    root = tmp_path / CMAKE_PACKAGE
    shutil.copytree(CMAKE_FIXTURE / CMAKE_PACKAGE, root)
    path = root / "CMakeLists.txt"
    path.write_text(
        path.read_text().replace("TARGETS available", "TARGETS available missing")
    )
    assert diagnose_workspace(scan_workspace(tmp_path)).diagnostics == ()


def test_cmake_target_installed_outside_package_libexec_is_missing(
    tmp_path: Path,
) -> None:
    root = tmp_path / CMAKE_PACKAGE
    shutil.copytree(CMAKE_FIXTURE / CMAKE_PACKAGE, root)
    path = root / "CMakeLists.txt"
    path.write_text(
        path.read_text().replace(
            "ament_package()",
            "install(TARGETS missing DESTINATION bin)\nament_package()",
        )
    )
    [finding] = diagnose_workspace(scan_workspace(tmp_path)).diagnostics
    assert finding.code == "DEP-007"
    assert "'missing'" in finding.detail


@pytest.mark.parametrize(
    "uncertain_command",
    [
        "include(install_nodes.cmake)",
        "add_subdirectory(src)",
        "install(CODE [[file(INSTALL script)]])",
        "install(SCRIPT configure.cmake)",
        "install(PROGRAMS scripts/smoke DESTINATION lib/${PROJECT_NAME} RENAME missing)",
        "install(DIRECTORY scripts/ DESTINATION lib/${PROJECT_NAME})",
        'install(TARGETS available DESTINATION "lib/${CUSTOM_NAME}")',
        'install(TARGETS "available;missing" DESTINATION lib/${PROJECT_NAME})',
        "install(TARGETS available DESTINATION [[lib/${PROJECT_NAME}]])",
        "install(TARGETS unavailable DESTINATION lib/${PROJECT_NAME})",
        "set_target_properties(available PROPERTIES OUTPUT_NAME missing)",
        "add_executable(aliased ALIAS available)",
        "if(SPECIAL_BUILD)\ninstall(TARGETS missing DESTINATION lib/${PROJECT_NAME})\nendif()",
        "install_custom_executable(missing)",
        "find_package(support_macros REQUIRED)",
        "ament_package(CONFIG_EXTRAS install_nodes.cmake)",
    ],
)
def test_cmake_install_ambiguity_is_an_unknown(
    tmp_path: Path, uncertain_command: str
) -> None:
    root = tmp_path / CMAKE_PACKAGE
    shutil.copytree(CMAKE_FIXTURE / CMAKE_PACKAGE, root)
    path = root / "CMakeLists.txt"
    path.write_text(
        path.read_text().replace(
            "ament_package()", f"{uncertain_command}\nament_package()"
        )
    )
    assert not any(
        finding.code == "DEP-007"
        for finding in diagnose_workspace(scan_workspace(tmp_path)).diagnostics
    )


@pytest.mark.parametrize(
    ("sources", "excluded"),
    [
        ('glob("launch/*launch.[pxy][yma]*")', False),
        ('glob("launch/*launch.[xy][ma]*")', True),
        ('glob("launch/*.xml") + glob("launch/*.yaml")', True),
        ('glob("launch/*.xml") + glob("launch/*.py")', False),
        ('glob("launch/*.xml") + glob(dynamic)', False),
    ],
)
def test_python_resource_glob_combinations(tmp_path, sources, excluded):
    root = shutil.copytree(FIXTURE / PACKAGE, tmp_path / PACKAGE)
    setup = root / "setup.py"
    setup.write_text(
        "from glob import glob\n"
        + setup.read_text().replace(
            '["launch/available.launch.py", "launch/missing.launch.py"]',
            sources,
        )
    )
    observed = [
        item
        for item in diagnose_workspace(scan_workspace(tmp_path)).diagnostics
        if item.code == "DEP-009"
    ]
    assert bool(observed) is excluded
    if excluded:
        assert "launch/available.launch.py" in observed[0].detail


@pytest.mark.parametrize(
    "declaration, expression",
    [
        ("", """["installed = " + package_name + ".command:main"]"""),
        ("", """[f"installed = {package_name}.command:main"]"""),
        ("command='installed'\n", """[f"{command} = {package_name}.command:main"]"""),
        ("scripts = ['installed = fixture:main']\n", "scripts"),
        (
            "scripts = ['installed = fixture:main']\n",
            "scripts + ['extra = fixture:other']",
        ),
        ("", """["installed = fixture:main"] + ["missing_entry = fixture:other"]"""),
    ],
)
def test_static_console_script_expressions(tmp_path, declaration, expression):
    root = tmp_path / PACKAGE
    shutil.copytree(FIXTURE / PACKAGE, root)
    path = root / "setup.py"
    text = (
        path.read_text()
        .replace("setup(\n", declaration + "setup(\n")
        .replace('["installed = launch_executable_fixture.command:main"]', expression)
    )
    path.write_text(text)
    report = diagnose_workspace(scan_workspace(tmp_path))
    faults = [d for d in report.diagnostics if d.code == "DEP-007"]
    if "missing_entry" in expression:
        assert not faults
    else:
        assert len(faults) == 1 and "missing_entry" in faults[0].detail


@pytest.mark.parametrize(
    "declaration, expression",
    [
        ("scripts = []\nscripts.append('missing_entry = fixture:run')\n", "scripts"),
        ("scripts = []\nother = scripts\n", "scripts"),
        ("scripts = []\nscripts += discover()\n", "scripts"),
        ("scripts = []\n", "scripts + ('x = fixture:main',)"),
        ("command='old'\ncommand='installed'\n", """[f"{command} = fixture:main"]"""),
        ("", """[f"{dynamic()} = fixture:main"]"""),
        ("", """[f"{package_name!s} = fixture:main"]"""),
        ("", """['installed = fixture:main','installed = fixture:other']"""),
        ("", """['installed = fixture:main\\nmissing_entry = fixture:other']"""),
        ("", """['installed = fixture:main'] + dynamic()"""),
        ("", " + ".join(["[]"] * 33)),
    ],
)
def test_ambiguous_or_mutated_console_scripts_stay_unresolved(
    tmp_path, declaration, expression
):
    root = tmp_path / PACKAGE
    shutil.copytree(FIXTURE / PACKAGE, root)
    path = root / "setup.py"
    path.write_text(
        path.read_text()
        .replace("setup(\n", declaration + "setup(\n")
        .replace('["installed = launch_executable_fixture.command:main"]', expression)
    )
    report = diagnose_workspace(scan_workspace(tmp_path))
    assert not any(item.code == "DEP-007" for item in report.diagnostics)


def test_combined_console_scripts_preserve_installed_source_anchor(tmp_path):
    root = tmp_path / PACKAGE
    shutil.copytree(FIXTURE / PACKAGE, root)
    setup = root / "setup.py"
    setup.write_text(
        setup.read_text()
        .replace(
            "setup(\n",
            'scripts = [f"installed = {package_name}.command:main"]\nsetup(\n',
        )
        .replace(
            '["installed = launch_executable_fixture.command:main"]',
            'scripts + ["second = " + package_name + ".command:main"]',
        )
    )
    launch = root / "launch/available.launch.py"
    launch.write_text(
        launch.read_text().replace(
            'executable="installed"',
            'executable="second", name="combined", namespace="/"',
        )
    )
    scanned = scan_workspace(tmp_path)
    [finding] = diagnose_workspace(scanned).diagnostics
    assert finding.code == "DEP-007" and "missing_entry" in finding.detail
    [source] = resolve_launch_sources(scanned)
    assert source.node.fqn == "/combined"
    assert source.source_file == f"{PACKAGE}/{PACKAGE}/command.py"
