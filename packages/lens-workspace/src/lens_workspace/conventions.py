"""Infer scaffold conventions from confined, read-only workspace evidence."""

import configparser
import re
from collections.abc import Iterable
from dataclasses import dataclass, replace
from pathlib import PurePosixPath
from typing import Literal

from lens_core.models import QoS

from ._paths import read_workspace_file
from .authoring_scaffold import (
    MAX_PUBLISHER_DEPTH,
    NamingStyle,
    ScaffoldLanguage,
    TestLayout,
)
from .codegraph import CodeGraph, extract_code_graph
from .scanner import WorkspaceScan

BuildType = Literal["ament_python", "ament_cmake"]
Formatter = Literal["clang-format", "flake8", "ruff", "editorconfig"]

_BUILD_TYPE_BY_LANGUAGE: dict[ScaffoldLanguage, BuildType] = {
    "python": "ament_python",
    "cpp": "ament_cmake",
}
_FORMATTERS: dict[str, Formatter] = {
    ".clang-format": "clang-format",
    "_clang-format": "clang-format",
    ".flake8": "flake8",
    "setup.cfg": "flake8",
    "tox.ini": "flake8",
    ".ruff.toml": "ruff",
    "ruff.toml": "ruff",
    ".editorconfig": "editorconfig",
}
_CPLUSPLUS = frozenset({".cc", ".cpp", ".cxx", ".hh", ".hpp", ".hxx"})
_SUPPORT_DIRECTORIES = frozenset(
    {"benchmarks", "docs", "examples", "launch", "test", "tests"}
)
_MAX_EVIDENCE = 12
_MAX_CONFIG_ROOTS = 32
_MAX_CONFIG_BYTES = 64 * 1024
_MAX_HEADER_LINES = 32
_PYTHON_PREAMBLE = re.compile(r"(?:\s+|\#[^\r\n]*)*")
_CPP_PREAMBLE = re.compile(r"(?:\s+|//[^\r\n]*|/\*.*?\*/)*", re.DOTALL)
_SPDX_LINE = re.compile(
    r"^[ \t]*(?:\#|//|/\*+|\*)?[ \t]*SPDX-License-Identifier:[ \t]*"
    r"([A-Za-z0-9][A-Za-z0-9.+-]{0,79})[ \t]*(?:\*/)?[ \t]*$",
    re.MULTILINE,
)
_NAMING_PATTERNS: tuple[tuple[NamingStyle, re.Pattern[str]], ...] = (
    ("snake_case", re.compile(r"[a-z][a-z0-9]*(?:_[a-z0-9]+)+")),
    ("camelCase", re.compile(r"[a-z][a-z0-9]*(?:[A-Z][a-z0-9]+)+")),
    ("PascalCase", re.compile(r"(?:[A-Z][a-z0-9]+)+")),
)


@dataclass(frozen=True)
class FormatterConfig:
    formatter: Formatter
    path: str


@dataclass(frozen=True)
class LicenseHeader:
    identifier: str
    paths: tuple[str, ...]


@dataclass(frozen=True)
class WorkspaceConventions:
    language: ScaffoldLanguage | None
    build_type: BuildType | None
    python_sources: tuple[str, ...]
    cpp_sources: tuple[str, ...]
    build_manifests: tuple[str, ...]
    test_layout: TestLayout | None
    test_directories: tuple[str, ...]
    formatter_configs: tuple[FormatterConfig, ...]
    python_naming: NamingStyle | None = None
    cpp_naming: NamingStyle | None = None
    license_header: LicenseHeader | None = None
    parameter_naming: NamingStyle | None = None
    parameter_sources: tuple[str, ...] = ()
    publisher_depth: int | None = None
    publisher_sources: tuple[str, ...] = ()

    @property
    def scaffold_language(self) -> ScaffoldLanguage | None:
        """Suggest a default only when production source and build metadata agree."""
        if (
            self.language is not None
            and self.build_type == _BUILD_TYPE_BY_LANGUAGE[self.language]
        ):
            return self.language
        return None


def _has_flake8_section(content: bytes) -> bool:
    parser = configparser.ConfigParser(interpolation=None)
    try:
        parser.read_string(content.decode("utf-8-sig"))
    except (UnicodeError, configparser.Error, ValueError):
        return False
    return parser.has_section("flake8")


def _formatter_configs(scan: WorkspaceScan) -> tuple[FormatterConfig, ...]:
    roots = [".", *sorted({pkg.path for pkg in scan.packages} - {"."})]
    found: list[FormatterConfig] = []
    for root in roots[:_MAX_CONFIG_ROOTS]:
        for name, formatter in _FORMATTERS.items():
            path = (PurePosixPath(root) / name).as_posix()
            try:
                content = read_workspace_file(scan.root, path, _MAX_CONFIG_BYTES)
            except (OSError, ValueError):
                continue
            if name in {"setup.cfg", "tox.ini"} and not _has_flake8_section(content):
                continue
            found.append(FormatterConfig(formatter, path))
    return tuple(found)


def _naming_style(names: Iterable[str]) -> NamingStyle | None:
    styles: list[NamingStyle] = []
    for name in names:
        if re.fullmatch(r"[a-z][a-z0-9]*", name):
            continue
        matched = next(
            (style for style, pattern in _NAMING_PATTERNS if pattern.fullmatch(name)),
            None,
        )
        if matched is None:
            return None
        styles.append(matched)
    return styles[0] if len(styles) >= 2 and len(set(styles)) == 1 else None


def _source_naming(paths: list[str]) -> NamingStyle | None:
    return _naming_style(PurePosixPath(path).stem.lstrip("_") for path in paths)


def _parameter_naming(graph: CodeGraph) -> tuple[NamingStyle | None, tuple[str, ...]]:
    parameters = [
        item
        for item in graph.entities
        if item.kind == "parameter" and item.resolved_name != "use_sim_time"
    ]
    if any(item.dynamic for item in parameters):
        return None, ()
    style = _naming_style(
        {item.resolved_name for item in parameters if item.resolved_name is not None}
    )
    return style, tuple(sorted({item.file for item in parameters})) if style else ()


def _publisher_depth(graph: CodeGraph) -> tuple[int | None, tuple[str, ...]]:
    publishers = [
        item
        for item in graph.entities
        if item.kind == "publisher" and item.msg_type == "std_msgs/msg/String"
    ]
    depths: set[int] = set()
    topics: set[str] = set()
    for item in publishers:
        qos = item.qos
        if (
            item.dynamic
            or item.resolved_name is None
            or qos is None
            or qos.depth is None
            or not 1 <= qos.depth <= MAX_PUBLISHER_DEPTH
            or qos != QoS(depth=qos.depth, history="keep_last")
        ):
            return None, ()
        depths.add(qos.depth)
        topics.add(item.resolved_name)
    if len(topics) < 2 or len(depths) != 1:
        return None, ()
    return depths.pop(), tuple(sorted({item.file for item in publishers}))


def _license_header(scan: WorkspaceScan, paths: list[str]) -> LicenseHeader | None:
    if len(paths) < 2:
        return None
    identifiers = set()
    for path in paths:
        try:
            content = read_workspace_file(scan.root, path, _MAX_CONFIG_BYTES)
            lines = content.decode("utf-8-sig").splitlines()[:_MAX_HEADER_LINES]
        except (OSError, ValueError):
            return None
        preamble = _PYTHON_PREAMBLE if path.endswith(".py") else _CPP_PREAMBLE
        match = preamble.match("\n".join(lines))
        assert match is not None
        tags = _SPDX_LINE.findall(match[0])
        if len(tags) != 1:
            return None
        identifiers.add(tags[0])
    if len(identifiers) != 1:
        return None
    return LicenseHeader(identifiers.pop(), tuple(sorted(paths)))


def detect_workspace_conventions(scan: WorkspaceScan) -> WorkspaceConventions:
    """Report observed conventions and abstain where package or language evidence conflicts."""
    packages = {pkg.path for pkg in scan.packages}
    python_sources: list[str] = []
    cpp_sources: list[str] = []
    python_complete = cpp_complete = True
    test_paths: dict[TestLayout, set[str]] = {"test": set(), "tests": set()}
    for item in scan.files:
        if item.package_path is None or item.package_path not in packages:
            continue
        relative = PurePosixPath(item.path).relative_to(item.package_path)
        if len(relative.parts) > 1 and item.kind in {
            "python",
            "cpp",
            "launch",
            "cmake",
        }:
            for layout, paths in test_paths.items():
                if relative.parts[0] == layout:
                    paths.add((PurePosixPath(item.package_path) / layout).as_posix())
        if _SUPPORT_DIRECTORIES.intersection(relative.parts[:-1]):
            continue
        if (
            item.kind == "python"
            and relative.name not in {"__init__.py", "conftest.py"}
            and not relative.name.startswith("test_")
            and not relative.stem.endswith("_test")
        ):
            if len(python_sources) < _MAX_EVIDENCE:
                python_sources.append(item.path)
            else:
                python_complete = False
        elif item.kind == "cpp" and relative.suffix.lower() in _CPLUSPLUS:
            if len(cpp_sources) < _MAX_EVIDENCE:
                cpp_sources.append(item.path)
            else:
                cpp_complete = False

    language: ScaffoldLanguage | None = None
    build_type: BuildType | None = None
    if not scan.issues:
        if python_sources and not cpp_sources:
            language = "python"
        elif cpp_sources and not python_sources:
            language = "cpp"
        observed_build_types = {pkg.build_type for pkg in scan.packages}
        for supported in _BUILD_TYPE_BY_LANGUAGE.values():
            if observed_build_types == {supported}:
                build_type = supported

    layouts = [layout for layout, paths in test_paths.items() if paths]
    parameter_naming, parameter_sources = (None, ())
    publisher_depth, publisher_sources = (None, ())
    source_paths = set(python_sources + cpp_sources)
    if source_paths and python_complete and cpp_complete and not scan.issues:
        graph = extract_code_graph(
            replace(
                scan,
                files=tuple(item for item in scan.files if item.path in source_paths),
            )
        )
        if not graph.issues:
            parameter_naming, parameter_sources = _parameter_naming(graph)
            publisher_depth, publisher_sources = _publisher_depth(graph)
    return WorkspaceConventions(
        language=language,
        build_type=build_type,
        python_sources=tuple(python_sources),
        cpp_sources=tuple(cpp_sources),
        build_manifests=tuple(
            pkg.manifest_path for pkg in scan.packages[:_MAX_EVIDENCE]
        ),
        test_layout=layouts[0] if len(layouts) == 1 and not scan.issues else None,
        test_directories=tuple(
            sorted(set().union(*test_paths.values()))[:_MAX_EVIDENCE]
        ),
        formatter_configs=_formatter_configs(scan),
        python_naming=_source_naming(python_sources)
        if python_complete and not scan.issues
        else None,
        cpp_naming=_source_naming(cpp_sources)
        if cpp_complete and not scan.issues
        else None,
        license_header=_license_header(scan, [*python_sources, *cpp_sources])
        if python_complete and cpp_complete and not scan.issues
        else None,
        parameter_naming=parameter_naming,
        parameter_sources=parameter_sources,
        publisher_depth=publisher_depth,
        publisher_sources=publisher_sources,
    )
