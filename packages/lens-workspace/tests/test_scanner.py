from pathlib import Path

import pytest
from lens_workspace import scan_workspace


def write(root: Path, relative_path: str, content: str = "") -> Path:
    path = root / relative_path
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")
    return path


def manifest(name: str, body: str = "", build_type: str | None = None) -> str:
    build_export = (
        f"<export><build_type>{build_type}</build_type></export>" if build_type else ""
    )
    return f"""<package format="3">
      <name>{name}</name><version>1.0.0</version><description>Fixture</description>
      <maintainer email="fixtures@example.org">Fixture</maintainer><license>Private</license>
      {body}{build_export}
    </package>"""


def test_scan_discovers_package_build_types_dependencies_and_assets(
    tmp_path: Path,
) -> None:
    write(
        tmp_path,
        "src/app/package.xml",
        manifest(
            "app",
            '<depend version_gte="1.0.0">interfaces</depend>'
            "<exec_depend condition=\"$ROS_DISTRO == 'jazzy'\">other</exec_depend>"
            "<group_depend>simulators</group_depend>",
            "ament_python",
        ),
    )
    write(tmp_path, "src/app/setup.py", "raise AssertionError('must never execute')")
    write(tmp_path, "src/app/setup.cfg")
    write(tmp_path, "src/app/app/main.py")
    write(tmp_path, "src/app/launch/demo.launch.py")
    write(tmp_path, "src/app/launch/demo.launch.xml")
    write(tmp_path, "src/app/launch/demo.launch.yaml")
    write(tmp_path, "src/app/config/params.yaml")
    write(tmp_path, "src/app/urdf/robot.urdf.xacro")
    write(tmp_path, "src/app/Dockerfile.dev")
    write(tmp_path, ".github/workflows/test.yml")
    write(
        tmp_path,
        "src/interfaces/package.xml",
        manifest(
            "interfaces", "<member_of_group>simulators</member_of_group>", "ament_cmake"
        ),
    )
    write(tmp_path, "src/interfaces/CMakeLists.txt")
    write(tmp_path, "src/interfaces/msg/Data.msg")
    write(tmp_path, "src/interfaces/srv/Reset.srv")
    write(tmp_path, "src/interfaces/action/Move.action")
    write(tmp_path, "src/interfaces/src/node.cpp")
    write(tmp_path, "src/libs/package.xml", manifest("libs", build_type="cmake"))

    scan = scan_workspace(tmp_path)

    assert [item.name for item in scan.packages] == ["app", "interfaces", "libs"]
    assert [item.build_type for item in scan.packages] == [
        "ament_python",
        "ament_cmake",
        "cmake",
    ]
    assert scan.issues == ()
    assert scan.dependencies_by_package == {
        "app": ("interfaces",),
        "interfaces": (),
        "libs": (),
    }
    assert scan.packages[0].dependencies[0].version_constraints == (
        ("version_gte", "1.0.0"),
    )
    assert scan.packages[0].dependencies[1].condition == "$ROS_DISTRO == 'jazzy'"
    assert scan.packages[1].group_memberships[0].name == "simulators"
    assert {file.kind for file in scan.files} == {
        "manifest",
        "python_setup",
        "python",
        "launch",
        "parameter_yaml_candidate",
        "urdf",
        "dockerfile",
        "ci",
        "cmake",
        "interface",
        "cpp",
    }
    assert [file.path for file in scan.files] == sorted(
        file.path for file in scan.files
    )
    assert next(file for file in scan.files if file.kind == "ci").package_path is None
    assert scan == scan_workspace(tmp_path)


def test_scan_reports_malformed_manifest_and_duplicate_names(tmp_path: Path) -> None:
    write(tmp_path, "alpha/package.xml", manifest("duplicate"))
    write(tmp_path, "beta/package.xml", manifest("duplicate"))
    write(tmp_path, "invalid_xml/package.xml", "<package>")
    write(
        tmp_path, "invalid_version/package.xml", manifest("bad").replace("1.0.0", "1")
    )
    write(
        tmp_path,
        "unsupported/package.xml",
        manifest("future").replace('format="3"', 'format="4"'),
    )

    scan = scan_workspace(tmp_path)

    assert [(pkg.path, pkg.name, pkg.build_type) for pkg in scan.packages] == [
        ("alpha", "duplicate", "catkin"),
        ("beta", "duplicate", "catkin"),
    ]
    assert scan.dependencies_by_package == {}
    assert [(issue.path, issue.code) for issue in scan.issues] == [
        ("alpha/package.xml", "duplicate_package"),
        ("beta/package.xml", "duplicate_package"),
        ("invalid_version/package.xml", "invalid_manifest"),
        ("invalid_xml/package.xml", "invalid_manifest"),
        ("unsupported/package.xml", "invalid_manifest"),
    ]


def test_scan_avoids_ignored_nested_artifacts_and_links(tmp_path: Path) -> None:
    root = tmp_path / "workspace"
    write(root, "src/real/package.xml", manifest("real"))
    write(root, "src/real/test/nested/package.xml", manifest("nested"))
    write(root, "src/ignored/COLCON_IGNORE")
    write(root, "src/ignored/pkg/package.xml", manifest("ignored"))
    write(root, "build/cache/package.xml", manifest("build_artifact"))
    write(root, ".git/hooks/hook.py")
    write(root, "src/real/.env.local.py")
    write(root, "src/real/private_secret.py")
    external = write(tmp_path, "external/package.xml", manifest("external"))
    (root / "src" / "linked_dir").symlink_to(external.parent, target_is_directory=True)
    (root / "src" / "real" / "jump.py").symlink_to(external)
    linked_manifest = root / "linked_manifest" / "package.xml"
    linked_manifest.parent.mkdir()
    linked_manifest.symlink_to(external)

    scan = scan_workspace(root)

    assert [pkg.name for pkg in scan.packages] == ["real"]
    assert [file.path for file in scan.files] == ["src/real/package.xml"]


def test_scan_reports_doctype_as_invalid_and_never_expands_entities(
    tmp_path: Path,
) -> None:
    write(
        tmp_path,
        "pkg/package.xml",
        '<!DOCTYPE package [<!ENTITY name "expanded">]>' + manifest("&name;"),
    )

    scan = scan_workspace(tmp_path)

    assert scan.packages == ()
    assert scan.issues[0].code == "invalid_manifest"
    assert "DOCTYPE" in scan.issues[0].detail


def test_scan_ignores_bad_xml_encoding_and_continues(tmp_path: Path) -> None:
    write(
        tmp_path,
        "invalid/package.xml",
        '<?xml version="1.0" encoding="unknown-encoding"?>' + manifest("invalid"),
    )
    write(tmp_path, "valid/package.xml", manifest("valid"))

    scan = scan_workspace(tmp_path)

    assert [package.name for package in scan.packages] == ["valid"]
    assert scan.issues[0].code == "invalid_manifest"


def test_scan_detects_conditional_build_types_without_evaluating_environment(
    tmp_path: Path,
) -> None:
    write(
        tmp_path,
        "package.xml",
        manifest(
            "conditional",
            "<export>"
            '<build_type condition="$ROS_VERSION == 1">catkin</build_type>'
            '<build_type condition="$ROS_VERSION == 2">ament_cmake</build_type>'
            "</export>",
        ),
    )

    (package,) = scan_workspace(tmp_path).packages

    assert package.build_type is None
    assert package.path == "."
    assert [export.name for export in package.build_types] == ["catkin", "ament_cmake"]


def test_scan_requires_existing_directory(tmp_path: Path) -> None:
    with pytest.raises(FileNotFoundError):
        scan_workspace(tmp_path / "missing")
    with pytest.raises(NotADirectoryError):
        scan_workspace(write(tmp_path, "file"))
