"""Discover ROS manifests and relevant workspace files without running project code."""

import os
import re
import stat
import xml.etree.ElementTree as ET
from collections import Counter
from dataclasses import dataclass
from pathlib import Path
from typing import Literal
from xml.parsers import expat

from ._paths import is_denied_component, read_workspace_file

FileKind = Literal[
    "manifest",
    "cmake",
    "python_setup",
    "python",
    "cpp",
    "launch",
    "parameter_yaml_candidate",
    "interface",
    "urdf",
    "dockerfile",
    "ci",
]
IssueCode = Literal["invalid_manifest", "duplicate_package", "read_error"]

MANIFEST_FILENAME = "package.xml"
MAX_MANIFEST_BYTES = 1024 * 1024
PACKAGE_NAME = re.compile(r"[a-zA-Z0-9][a-zA-Z0-9_-]*")
PACKAGE_VERSION = re.compile(r"[0-9]+\.[0-9]+\.[0-9]+")
IGNORE_MARKERS = frozenset({"COLCON_IGNORE", "AMENT_IGNORE", "CATKIN_IGNORE"})
BUILD_OUTPUTS = frozenset({"build", "install", "log"})
CI_DIRECTORIES = frozenset({".github", ".circleci", ".buildkite", ".gitlab"})
CI_FILES = frozenset(
    {".gitlab-ci.yml", ".gitlab-ci.yaml", "Jenkinsfile", "azure-pipelines.yml"}
)
DEPENDENCY_TAGS = frozenset(
    {
        "depend",
        "build_depend",
        "build_export_depend",
        "buildtool_depend",
        "buildtool_export_depend",
        "exec_depend",
        "run_depend",
        "test_depend",
        "doc_depend",
    }
)
VERSION_ATTRIBUTES = frozenset(
    {"version_eq", "version_gte", "version_gt", "version_lte", "version_lt"}
)


@dataclass(frozen=True)
class Declaration:
    name: str
    condition: str | None = None


@dataclass(frozen=True)
class Dependency(Declaration):
    tag: str = "depend"
    version_constraints: tuple[tuple[str, str], ...] = ()


@dataclass(frozen=True)
class WorkspacePackage:
    name: str
    path: str
    manifest_path: str
    format: int
    version: str
    build_types: tuple[Declaration, ...]
    dependencies: tuple[Dependency, ...]
    group_dependencies: tuple[Declaration, ...]
    group_memberships: tuple[Declaration, ...]

    @property
    def build_type(self) -> str | None:
        if not self.build_types:
            return "catkin"
        if len(self.build_types) == 1 and self.build_types[0].condition is None:
            return self.build_types[0].name
        return None


@dataclass(frozen=True)
class WorkspaceFile:
    path: str
    kind: FileKind
    package_path: str | None


@dataclass(frozen=True)
class ScanIssue:
    path: str
    code: IssueCode
    detail: str


@dataclass(frozen=True)
class WorkspaceScan:
    root: Path
    packages: tuple[WorkspacePackage, ...]
    files: tuple[WorkspaceFile, ...]
    issues: tuple[ScanIssue, ...]

    @property
    def dependencies_by_package(self) -> dict[str, tuple[str, ...]]:
        """Possible local edges among unique names, before condition evaluation."""
        counts = Counter(package.name for package in self.packages)
        local_packages = {
            package.name: package
            for package in self.packages
            if counts[package.name] == 1
        }
        groups: dict[str, set[str]] = {}
        for package in local_packages.values():
            for membership in package.group_memberships:
                groups.setdefault(membership.name, set()).add(package.name)

        graph: dict[str, tuple[str, ...]] = {}
        for package in local_packages.values():
            targets = {
                dependency.name
                for dependency in package.dependencies
                if dependency.name in local_packages
            }
            for group in package.group_dependencies:
                targets.update(groups.get(group.name, ()))
            graph[package.name] = tuple(sorted(targets))
        return graph


class _ManifestTreeBuilder(ET.TreeBuilder):
    def doctype(self, name: str, pubid: str | None, system: str | None) -> None:
        raise ValueError("DOCTYPE declarations are disabled for package manifests")


def _value(element: ET.Element) -> str:
    value = "".join(element.itertext()).strip()
    if not value:
        raise ValueError(f"<{element.tag}> must have a value")
    return value


def _required(parent: ET.Element, tag: str) -> ET.Element:
    elements = parent.findall(tag)
    if len(elements) != 1:
        raise ValueError(f"Expected exactly one <{tag}> element")
    return elements[0]


def _declaration(element: ET.Element) -> Declaration:
    return Declaration(_value(element), element.get("condition"))


def _manifest_anchors(
    content: bytes, wanted: set[tuple[str, str]]
) -> tuple[tuple[str, int, int], ...]:
    """Find exact tags in the same bytes already validated by _parse_manifest."""
    parser = expat.ParserCreate(namespace_separator=" ")
    depth = 0
    element: tuple[str, int, int, list[str]] | None = None
    anchors: list[tuple[str, int, int]] = []

    def start(tag: str, attrs: dict[str, str]) -> None:
        nonlocal depth, element
        depth += 1
        if depth == 2 and tag in DEPENDENCY_TAGS and "condition" not in attrs:
            element = (
                tag,
                parser.CurrentLineNumber,
                parser.CurrentColumnNumber + 1,
                [],
            )
        else:
            element = None

    def end(_tag: str) -> None:
        nonlocal depth, element
        if element is not None:
            tag, line, column, parts = element
            key = "".join(parts).strip()
            if (tag, key) in wanted:
                anchors.append((key, line, column))
        element = None
        depth -= 1

    def characters(data: str) -> None:
        if element is not None:
            element[3].append(data)

    parser.StartElementHandler = start
    parser.EndElementHandler = end
    parser.CharacterDataHandler = characters
    parser.Parse(content, True)
    return tuple(anchors)


def _parse_manifest(content: bytes, path: str, manifest_path: str) -> WorkspacePackage:
    root = ET.fromstring(content, parser=ET.XMLParser(target=_ManifestTreeBuilder()))
    if root.tag != "package":
        raise ValueError("Manifest root must be <package>")
    format_value = root.get("format", "1")
    if format_value not in {"1", "2", "3"}:
        raise ValueError("Supported manifest formats are 1, 2 and 3")

    name = _value(_required(root, "name"))
    version = _value(_required(root, "version"))
    if not PACKAGE_NAME.fullmatch(name) or not PACKAGE_VERSION.fullmatch(version):
        raise ValueError(
            "Manifest requires a valid package name and numeric X.Y.Z version"
        )
    _value(_required(root, "description"))
    maintainers = root.findall("maintainer")
    if not maintainers:
        raise ValueError("Manifest requires a maintainer name and email")
    for maintainer in maintainers:
        _value(maintainer)
        if not maintainer.get("email", "").strip():
            raise ValueError("Manifest requires a maintainer name and email")
    licenses = root.findall("license")
    if not licenses:
        raise ValueError("Manifest requires at least one <license> element")
    for license_element in licenses:
        _value(license_element)

    dependencies = tuple(
        Dependency(
            name=_value(element),
            condition=element.get("condition"),
            tag=element.tag,
            version_constraints=tuple(
                sorted(
                    (key, value)
                    for key, value in element.items()
                    if key in VERSION_ATTRIBUTES
                )
            ),
        )
        for element in root
        if element.tag in DEPENDENCY_TAGS
    )
    build_types = tuple(
        _declaration(element) for element in root.findall("./export/build_type")
    )
    if sum(build.condition is None for build in build_types) > 1:
        raise ValueError("Manifest has multiple unconditional <build_type> values")

    return WorkspacePackage(
        name=name,
        path=path,
        manifest_path=manifest_path,
        format=int(format_value),
        version=version,
        build_types=build_types,
        dependencies=dependencies,
        group_dependencies=tuple(
            _declaration(element) for element in root.findall("group_depend")
        ),
        group_memberships=tuple(
            _declaration(element) for element in root.findall("member_of_group")
        ),
    )


def _file_kind(path: Path) -> FileKind | None:
    name, suffix = path.name, path.suffix.lower()
    if name == MANIFEST_FILENAME:
        return "manifest"
    if name == "CMakeLists.txt" or suffix == ".cmake":
        return "cmake"
    if name in {"setup.py", "setup.cfg", "pyproject.toml"}:
        return "python_setup"
    if name in CI_FILES or (
        suffix in {".yml", ".yaml"} and CI_DIRECTORIES.intersection(path.parts)
    ):
        return "ci"
    if (
        name == "Dockerfile"
        or name.startswith("Dockerfile.")
        or suffix == ".dockerfile"
    ):
        return "dockerfile"
    if suffix in {".py", ".xml", ".yaml", ".yml"} and (
        path.stem.endswith("launch") or "launch" in path.parts[:-1]
    ):
        return "launch"
    if suffix in {".yaml", ".yml"}:
        return "parameter_yaml_candidate"
    if suffix in {".msg", ".srv", ".action", ".idl"}:
        return "interface"
    if suffix in {".urdf", ".xacro"}:
        return "urdf"
    if suffix == ".py":
        return "python"
    if suffix in {".cpp", ".cc", ".cxx", ".h", ".hh", ".hpp", ".hxx"}:
        return "cpp"
    return None


def _should_descend(directory: Path, name: str) -> bool:
    return (
        (not name.startswith(".") or name in CI_DIRECTORIES)
        and not is_denied_component(name)
        and name not in {"node_modules", "__pycache__"}
        and not (directory == Path(".") and name in BUILD_OUTPUTS)
    )


def scan_workspace(root: str | Path) -> WorkspaceScan:
    """Inventory one local workspace and collect manifest issues without stopping the scan."""
    resolved_root = Path(root).resolve(strict=True)
    if not resolved_root.is_dir():
        raise NotADirectoryError(str(resolved_root))

    packages: list[WorkspacePackage] = []
    files: list[WorkspaceFile] = []
    issues: list[ScanIssue] = []
    owners: dict[Path, str | None] = {}

    def report_read_error(error: OSError) -> None:
        path = (
            Path(error.filename).relative_to(resolved_root)
            if error.filename
            else Path(".")
        )
        issues.append(
            ScanIssue(
                path.as_posix(), "read_error", error.strerror or type(error).__name__
            )
        )

    for dirname, dirnames, filenames in os.walk(
        resolved_root, onerror=report_read_error
    ):
        directory = Path(dirname)
        relative = directory.relative_to(resolved_root)
        if IGNORE_MARKERS.intersection(filenames):
            dirnames.clear()
            continue

        owner = owners.get(relative.parent)
        manifest = directory / MANIFEST_FILENAME
        if MANIFEST_FILENAME in filenames and not manifest.is_symlink():
            if owner is not None:
                # Colcon stops package discovery at the first manifest boundary.
                dirnames.clear()
                continue
            owner = relative.as_posix()
            manifest_path = (relative / MANIFEST_FILENAME).as_posix()
            try:
                content = read_workspace_file(
                    resolved_root, manifest_path, MAX_MANIFEST_BYTES
                )
                packages.append(_parse_manifest(content, owner, manifest_path))
            except (ValueError, LookupError, ET.ParseError) as error:
                issues.append(
                    ScanIssue(manifest_path, "invalid_manifest", str(error)[:240])
                )
            except OSError as error:
                issues.append(
                    ScanIssue(
                        manifest_path,
                        "read_error",
                        error.strerror or type(error).__name__,
                    )
                )
        owners[relative] = owner

        dirnames[:] = sorted(
            name for name in dirnames if _should_descend(relative, name)
        )
        for name in filenames:
            path = relative / name
            kind = _file_kind(path)
            if kind is None or is_denied_component(name):
                continue
            try:
                if stat.S_ISREG((directory / name).lstat().st_mode):
                    files.append(WorkspaceFile(path.as_posix(), kind, owner))
            except OSError as error:
                report_read_error(error)

    counts = Counter(package.name for package in packages)
    for package in packages:
        if counts[package.name] > 1:
            issues.append(
                ScanIssue(
                    package.manifest_path,
                    "duplicate_package",
                    f"Duplicate name {package.name!r}",
                )
            )

    return WorkspaceScan(
        root=resolved_root,
        packages=tuple(sorted(packages, key=lambda item: item.path)),
        files=tuple(sorted(files, key=lambda item: item.path)),
        issues=tuple(sorted(issues, key=lambda item: (item.path, item.code))),
    )
