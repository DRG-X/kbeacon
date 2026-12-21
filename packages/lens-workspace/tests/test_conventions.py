from hashlib import sha256
from pathlib import Path

import pytest
from lens_workspace.authoring_scaffold import (
    ScaffoldSpec,
    ScaffoldTemplate,
    render_scaffold,
    with_workspace_conventions,
)
from lens_workspace.conventions import (
    FormatterConfig,
    LicenseHeader,
    detect_workspace_conventions,
)
from lens_workspace.scanner import scan_workspace

ROOT = Path(__file__).resolve().parents[3]


def _write(root: Path, relative: str, text: str) -> Path:
    path = root / relative
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


def _manifest(name: str, build_type: str | None) -> str:
    export = (
        f"<export><build_type>{build_type}</build_type></export>" if build_type else ""
    )
    return (
        f'<package format="3"><name>{name}</name><version>0.1.0</version>'
        '<description>Convention fixture</description><maintainer email="fixture@example.org">'
        "Fixture</maintainer><license>UNLICENSED</license>"
        f"{export}</package>"
    )


def _hashes(root: Path) -> dict[str, str]:
    return {
        path.relative_to(root).as_posix(): sha256(path.read_bytes()).hexdigest()
        for path in root.rglob("*")
        if path.is_file() and not path.is_symlink()
    }


def test_detects_language_and_build_style_in_existing_ros_fixture() -> None:
    fixture = ROOT / "fixtures/ws_launch_executables"
    before = _hashes(fixture)
    conventions = detect_workspace_conventions(scan_workspace(fixture))

    assert (conventions.language, conventions.build_type) == ("python", "ament_python")
    assert conventions.scaffold_language == "python"
    assert conventions.python_sources == (
        "launch_executable_fixture/launch_executable_fixture/command.py",
    )
    assert conventions.build_manifests == ("launch_executable_fixture/package.xml",)
    assert conventions.formatter_configs == ()
    assert _hashes(fixture) == before


def test_detects_cpp_workspace_and_reports_confined_formatters_and_tests(
    tmp_path: Path,
) -> None:
    workspace = tmp_path / "workspace"
    _write(workspace, "src/driver/package.xml", _manifest("driver", "ament_cmake"))
    _write(workspace, "src/driver/src/driver.cpp", "int main() { return 0; }\n")
    _write(
        workspace,
        "src/driver/launch/demo.launch.py",
        "raise RuntimeError('never run')\n",
    )
    _write(
        workspace, "src/driver/test/test_driver.py", "raise RuntimeError('never run')\n"
    )
    _write(
        workspace, "src/driver/examples/demo.py", "raise RuntimeError('never run')\n"
    )
    _write(workspace, "src/driver/driver/__init__.py", "")
    _write(
        workspace,
        "src/driver/setup.cfg",
        "[install]\ninstall_scripts=$base/lib/driver\n",
    )
    _write(workspace, ".clang-format", "BasedOnStyle: LLVM\n")
    _write(workspace, "src/driver/tox.ini", "[flake8]\nmax-line-length=88\n")
    _write(workspace, ".ruff.toml", "a" * 65537)
    outside = _write(tmp_path, "external.cfg", "[flake8]\nmax-line-length=88\n")
    (workspace / ".flake8").symlink_to(outside)
    (workspace / "src/driver/.editorconfig").symlink_to(outside)
    before = _hashes(workspace)
    conventions = detect_workspace_conventions(scan_workspace(workspace))

    assert (conventions.language, conventions.build_type) == ("cpp", "ament_cmake")
    assert conventions.scaffold_language == "cpp"
    assert conventions.cpp_sources == ("src/driver/src/driver.cpp",)
    assert conventions.python_sources == ()
    assert conventions.test_layout == "test"
    assert conventions.test_directories == ("src/driver/test",)
    assert conventions.formatter_configs == (
        FormatterConfig("clang-format", ".clang-format"),
        FormatterConfig("flake8", "src/driver/tox.ini"),
    )
    assert _hashes(workspace) == before


def test_abstains_on_mixed_sources_build_types_and_test_layouts(tmp_path: Path) -> None:
    _write(tmp_path, "cpp/package.xml", _manifest("control", "ament_cmake"))
    _write(tmp_path, "cpp/src/main.cpp", "int main() { return 0; }\n")
    _write(tmp_path, "cpp/tests/main.cpp", "int main() { return 0; }\n")
    _write(tmp_path, "py/package.xml", _manifest("monitor", "ament_python"))
    _write(tmp_path, "py/monitor/main.py", "print('fixture')\n")
    _write(tmp_path, "py/test/test_monitor.py", "def test_import(): pass\n")
    conventions = detect_workspace_conventions(scan_workspace(tmp_path))

    assert (
        conventions.language
        is conventions.build_type
        is conventions.scaffold_language
        is None
    )
    assert conventions.test_layout is None
    assert conventions.test_directories == ("cpp/tests", "py/test")
    assert conventions.cpp_sources == ("cpp/src/main.cpp",)
    assert conventions.python_sources == ("py/monitor/main.py",)
    assert conventions.build_manifests == ("cpp/package.xml", "py/package.xml")
    spec = ScaffoldSpec("node_py", "probe")
    assert with_workspace_conventions(spec, tmp_path, observed=conventions) == spec


@pytest.mark.parametrize(
    ("template", "test_file", "has_cmake"),
    [
        ("node_py", "test_node.py", False),
        ("node_cpp", "install_layout.cmake", True),
        ("interfaces_pkg", "verify_interfaces.cmake", True),
        ("launch_test", "test_probe_launch.py", False),
    ],
)
def test_scaffold_mirrors_unambiguous_test_directory(
    tmp_path: Path, template: ScaffoldTemplate, test_file: str, has_cmake: bool
) -> None:
    _write(tmp_path, "driver/package.xml", _manifest("driver", "ament_cmake"))
    _write(tmp_path, "driver/tests/check_driver.cmake", "# Existing test\n")
    before = _hashes(tmp_path)

    spec = with_workspace_conventions(ScaffoldSpec(template, "probe"), tmp_path)
    files = render_scaffold(spec)

    assert spec.test_layout == "tests"
    assert f"src/probe/tests/{test_file}" in files
    assert f"src/probe/test/{test_file}" not in files
    if has_cmake:
        assert f"/tests/{test_file}".encode() in files["src/probe/CMakeLists.txt"]
    if template == "node_py":
        assert b"[tool:pytest]\ntestpaths = tests\n" in files["src/probe/setup.cfg"]
    assert _hashes(tmp_path) == before


@pytest.mark.parametrize(
    ("second_key", "expected_style", "period_key"),
    [
        ("maxSpeed", "camelCase", "periodMs"),
        ("max_speed", None, "period_ms"),
    ],
)
def test_scaffold_matches_consistent_parameter_keys_in_source_yaml_and_test(
    tmp_path: Path, second_key: str, expected_style: str | None, period_key: str
) -> None:
    _write(tmp_path, "package.xml", _manifest("driver", "ament_python"))
    _write(
        tmp_path,
        "driver/driver.py",
        "from rclpy.node import Node\n\n"
        "class Driver(Node):\n"
        "    def __init__(self):\n"
        "        super().__init__('driver')\n"
        "        self.declare_parameter('retryLimit', 1)\n"
        f"        self.declare_parameter('{second_key}', 10)\n"
        "        self.get_parameter('retryLimit')\n"
        "        self.get_parameter('use_sim_time')\n",
    )
    conventions = detect_workspace_conventions(scan_workspace(tmp_path))
    assert conventions.parameter_naming == expected_style
    assert conventions.parameter_sources == (
        ("driver/driver.py",) if expected_style else ()
    )

    python = render_scaffold(
        with_workspace_conventions(
            ScaffoldSpec("node_py", "probe"), tmp_path, observed=conventions
        )
    )
    assert (
        f"declare_parameter('{period_key}', 1000)".encode()
        in python["src/probe/probe/probe.py"]
    )
    assert f"{period_key}: 1000".encode() in python["src/probe/config/probe.yaml"]
    assert (
        f"get_parameter('{period_key}')".encode()
        in python["src/probe/test/test_node.py"]
    )

    cpp = render_scaffold(
        with_workspace_conventions(
            ScaffoldSpec("node_cpp", "probe"), tmp_path, observed=conventions
        )
    )
    assert (
        f'declare_parameter<std::int64_t>("{period_key}", 1000)'.encode()
        in cpp["src/probe/src/probe.cpp"]
    )


@pytest.mark.parametrize(
    ("second_qos", "inferred"),
    [("7", 7), ("13", None), ("qos_profile_sensor_data", None)],
)
def test_scaffold_uses_consistent_string_publisher_depth(
    tmp_path: Path, second_qos: str, inferred: int | None
) -> None:
    _write(tmp_path, "package.xml", _manifest("driver", "ament_python"))
    _write(
        tmp_path,
        "driver/driver.py",
        "from rclpy.node import Node\n"
        "from rclpy.qos import qos_profile_sensor_data\n"
        "from std_msgs.msg import String\n\n"
        "class Driver(Node):\n"
        "    def __init__(self):\n"
        "        super().__init__('driver')\n"
        "        self.create_publisher(String, 'front_status', 7)\n"
        f"        self.create_publisher(String, 'back_status', {second_qos})\n",
    )
    conventions = detect_workspace_conventions(scan_workspace(tmp_path))
    assert conventions.publisher_depth == inferred
    assert conventions.publisher_sources == (("driver/driver.py",) if inferred else ())

    depth = inferred or 10
    python = render_scaffold(
        with_workspace_conventions(
            ScaffoldSpec("lifecycle_py", "probe"), tmp_path, observed=conventions
        )
    )
    assert (
        f"create_lifecycle_publisher(String, '~/status', {depth})".encode()
        in python["src/probe/probe/probe.py"]
    )
    cpp = render_scaffold(
        with_workspace_conventions(
            ScaffoldSpec("composable_cpp", "probe"), tmp_path, observed=conventions
        )
    )
    assert (
        f'create_publisher<std_msgs::msg::String>("~/status", {depth})'.encode()
        in cpp["src/probe/src/probe.cpp"]
    )


@pytest.mark.parametrize("build_type", ["ament_cmake", None])
def test_abstains_when_code_and_build_type_do_not_agree(
    tmp_path: Path, build_type: str | None
) -> None:
    _write(tmp_path, "package.xml", _manifest("monitor", build_type))
    _write(tmp_path, "monitor/main.py", "print('fixture')\n")
    conventions = detect_workspace_conventions(scan_workspace(tmp_path))

    assert conventions.language == "python"
    assert conventions.build_type == build_type
    assert conventions.scaffold_language is None


def test_collection_abstains_with_incomplete_manifest_evidence(tmp_path: Path) -> None:
    _write(tmp_path, "valid/package.xml", _manifest("monitor", "ament_python"))
    _write(tmp_path, "valid/monitor/main.py", "print('fixture')\n")
    _write(tmp_path, "broken/package.xml", "<package>")
    _write(tmp_path, "broken/src/main.cpp", "int main() { return 0; }\n")
    conventions = detect_workspace_conventions(scan_workspace(tmp_path))

    assert (
        conventions.language
        is conventions.build_type
        is conventions.scaffold_language
        is None
    )
    assert conventions.python_sources == ("valid/monitor/main.py",)
    assert conventions.cpp_sources == ()


def test_unrelated_sources_and_ignored_packages_are_not_convention_evidence(
    tmp_path: Path,
) -> None:
    _write(tmp_path, "helper.py", "print('workspace script')\n")
    _write(tmp_path, "src/ignored/COLCON_IGNORE", "")
    _write(tmp_path, "src/ignored/package.xml", _manifest("ignored", "ament_python"))
    _write(tmp_path, "src/ignored/ignored/main.py", "print('ignored')\n")
    conventions = detect_workspace_conventions(scan_workspace(tmp_path))

    assert (
        conventions.language
        is conventions.build_type
        is conventions.scaffold_language
        is None
    )
    assert (
        conventions.python_sources
        == conventions.cpp_sources
        == conventions.build_manifests
        == ()
    )


def test_python_metadata_and_test_helpers_do_not_count_as_source(
    tmp_path: Path,
) -> None:
    _write(tmp_path, "package.xml", _manifest("monitor", "ament_python"))
    _write(tmp_path, "setup.py", "raise RuntimeError('never run')\n")
    _write(tmp_path, "conftest.py", "raise RuntimeError('never run')\n")
    _write(tmp_path, "monitor/__init__.py", "")
    _write(tmp_path, "test/test_monitor.py", "def test_load(): pass\n")
    conventions = detect_workspace_conventions(scan_workspace(tmp_path))

    assert conventions.build_type == "ament_python"
    assert conventions.language is conventions.scaffold_language is None
    assert conventions.python_sources == ()
    assert conventions.test_layout == "test"

    _write(tmp_path, "monitor/_node.py", "print('fixture')\n")
    conventions = detect_workspace_conventions(scan_workspace(tmp_path))
    assert conventions.scaffold_language == "python"
    assert conventions.python_sources == ("monitor/_node.py",)


def test_reports_matching_spdx_headers_and_source_naming_without_writes(
    tmp_path: Path,
) -> None:
    _write(tmp_path, "cpp/package.xml", _manifest("driver", "ament_cmake"))
    _write(tmp_path, "py/package.xml", _manifest("control", "ament_python"))
    sources = {
        "cpp/src/MotorDriver.cpp": "// SPDX-License-Identifier: MIT\nint pulse();\n",
        "cpp/src/PowerSource.hpp": "/*\n * SPDX-License-Identifier: MIT\n */\nint power();\n",
        "py/control/pulse_count.py": "#!/usr/bin/env python3\n# SPDX-License-Identifier: MIT\npulse = 1\n",
        "py/control/base_limit.py": "# SPDX-License-Identifier: MIT\nlimit = 3\n",
    }
    for path, contents in sources.items():
        _write(tmp_path, path, contents)
    before = _hashes(tmp_path)

    conventions = detect_workspace_conventions(scan_workspace(tmp_path))
    assert conventions.python_naming == "snake_case"
    assert conventions.cpp_naming == "PascalCase"
    assert conventions.license_header == LicenseHeader("MIT", tuple(sorted(sources)))
    assert conventions.scaffold_language is None
    assert _hashes(tmp_path) == before


def test_scaffold_source_filenames_follow_consistent_language_conventions(
    tmp_path: Path,
) -> None:
    _write(tmp_path, "cpp/package.xml", _manifest("driver", "ament_cmake"))
    _write(tmp_path, "cpp/src/MotorDriver.cpp", "int motor();\n")
    _write(tmp_path, "cpp/src/PowerSource.cpp", "int power();\n")
    _write(tmp_path, "py/package.xml", _manifest("control", "ament_python"))
    _write(tmp_path, "py/control/pulseCount.py", "pulse = 1\n")
    _write(tmp_path, "py/control/baseLimit.py", "limit = 3\n")
    conventions = detect_workspace_conventions(scan_workspace(tmp_path))
    assert (conventions.python_naming, conventions.cpp_naming) == (
        "camelCase",
        "PascalCase",
    )
    python = render_scaffold(
        with_workspace_conventions(
            ScaffoldSpec("node_py", "state_probe"), tmp_path, observed=conventions
        )
    )
    root = "src/state_probe/"
    assert root + "state_probe/stateProbe.py" in python
    assert b"'state_probe = '" in python[root + "setup.py"]
    assert b"'stateProbe:main'" in python[root + "setup.py"]
    assert (
        b"from state_probe.stateProbe import StateProbeNode"
        in python[root + "test/test_node.py"]
    )
    assert b"executable='state_probe'" in python[root + "launch/state_probe.launch.py"]
    for template, declaration in (
        ("node_cpp", b"add_executable(state_probe src/StateProbe.cpp)"),
        ("composable_cpp", b"add_library(state_probe SHARED src/StateProbe.cpp)"),
    ):
        cpp = render_scaffold(
            with_workspace_conventions(
                ScaffoldSpec(template, "state_probe"), tmp_path, observed=conventions
            )
        )
        assert root + "src/StateProbe.cpp" in cpp
        assert declaration in cpp[root + "CMakeLists.txt"]
        assert b"name='state_probe'" in cpp[root + "launch/state_probe.launch.py"]
    _write(tmp_path, "py/control/other_source.py", "other = 2\n")
    mixed = render_scaffold(
        with_workspace_conventions(ScaffoldSpec("node_py", "state_probe"), tmp_path)
    )
    assert root + "state_probe/state_probe.py" in mixed


@pytest.mark.parametrize(
    "second_source",
    [
        "# SPDX-License-Identifier: Apache-2.0\nvalue = 1\n",
        "# SPDX-License-Identifier: MIT OR Apache-2.0\nvalue = 1\n",
        "value = 1\n# SPDX-License-Identifier: MIT\n",
        '"""SPDX-License-Identifier: MIT"""\nvalue = 1\n',
        "# SPDX-License-Identifier: MIT\n# SPDX-License-Identifier: MIT\nvalue = 1\n",
    ],
)
def test_license_header_needs_unambiguous_preamble_evidence(
    tmp_path: Path, second_source: str
) -> None:
    _write(tmp_path, "package.xml", _manifest("monitor", "ament_python"))
    _write(
        tmp_path, "monitor/base_limit.py", "# SPDX-License-Identifier: MIT\nlimit = 1\n"
    )
    _write(tmp_path, "monitor/pulseCount.py", second_source)
    conventions = detect_workspace_conventions(scan_workspace(tmp_path))

    assert conventions.license_header is None
    assert conventions.python_naming is None
