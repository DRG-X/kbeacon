"""Read a saved colcon console transcript without running a build."""

from __future__ import annotations

import re
from collections import Counter
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import Literal

from ._paths import is_denied_component, read_workspace_file
from .scanner import WorkspaceScan

_LOG_BYTES = 2 * 1024 * 1024
_MAX_LINE = 4096
_MAX_RESULTS = 500
_NAME = r"[A-Za-z0-9][A-Za-z0-9_-]{0,127}"
_COUNT = r"\d{1,8}"
_ANSI_COLOR = re.compile(r"\x1b\[[0-9;]{0,32}m")
_TERMINAL_CONTROL = re.compile(r"[\x00-\x08\x0b-\x1f\x7f-\x9f]")
_SECTION = re.compile(rf"--- (?:stderr|output): (?P<package>{_NAME})")
_START = re.compile(rf"Starting +>>> +(?P<package>{_NAME})")
_END = re.compile(
    rf"(?P<state>Finished|Failed|Aborted) +<<< +(?P<package>{_NAME}) "
    r"\[[^\[\],]{1,32}(?:, exited with code (?P<exit>-?\d{1,9}))?\]"
    r"(?:\s+\[ with test failures \])?"
)
_SUMMARY = re.compile(
    rf"Summary: (?P<count>{_COUNT}) packages? finished \[[^\[\]]{{1,32}}\]"
)
_SUMMARY_DETAIL = re.compile(
    rf"  (?P<count>{_COUNT}) packages? "
    r"(?:(?P<kind>failed|aborted|had stderr output|had test failures): (?P<names>.+)|(?P<blocked>not processed))"
)
_COMPILER = re.compile(
    r"(?P<path>.+?):(?P<line>[1-9]\d{0,8})(?::(?P<column>[1-9]\d{0,8}))?: "
    r"(?P<severity>fatal error|error|warning|note): (?P<message>.+)"
)
_CMAKE = re.compile(
    r"CMake (?P<severity>Error|Warning)(?: \(dev\))? at (?P<path>.+?):(?P<line>[1-9]\d{0,8})"
    r"(?: \((?P<command>[A-Za-z_][\w-]{0,127})\))?:"
)

PackageState = Literal["started", "finished", "failed", "aborted"]
Severity = Literal["error", "warning", "note"]
_STATES: dict[str, PackageState] = {
    "Finished": "finished",
    "Failed": "failed",
    "Aborted": "aborted",
}


@dataclass(frozen=True)
class BuildPackage:
    name: str
    state: PackageState
    log_line: int
    exit_code: int | None = None


@dataclass(frozen=True)
class BuildSummary:
    finished: int
    log_line: int
    failed: tuple[str, ...] | None
    aborted: tuple[str, ...] | None
    stderr: tuple[str, ...] | None
    test_failures: tuple[str, ...] | None
    not_processed: int | None


@dataclass(frozen=True)
class BuildSource:
    path: str
    line: int
    column: int | None


@dataclass(frozen=True)
class BuildDiagnostic:
    tool: Literal["compiler", "cmake"]
    severity: Severity
    message: str
    log_line: int
    package: str | None
    source: BuildSource | None


@dataclass(frozen=True)
class BuildLogReport:
    packages: tuple[BuildPackage, ...]
    diagnostics: tuple[BuildDiagnostic, ...]
    summary: BuildSummary | None
    truncated: bool


def _lines(workspace: WorkspaceScan, log_path: Path) -> tuple[list[str], bool]:
    path = log_path.absolute()
    parent = path.parent.resolve(strict=True)
    if path.is_relative_to(workspace.root) and not parent.is_relative_to(
        workspace.root
    ):
        raise ValueError("Build log is outside the selected workspace")
    if any(is_denied_component(part) for part in (*path.parts, *parent.parts)):
        raise ValueError("Build log is outside the readable scope")
    data = read_workspace_file(parent, path.name, _LOG_BYTES)
    if b"\0" in data:
        raise ValueError("Expected a plain text colcon build log")
    lines = []
    truncated = False
    for raw in data.decode("utf-8-sig", errors="replace").split("\n"):
        if len(raw) > _MAX_LINE:
            truncated = True
            lines.append("")
            continue
        text = _ANSI_COLOR.sub("", raw.rstrip("\r")).rstrip()
        # Preserve physical line numbers while ignoring terminal-control content.
        lines.append("" if _TERMINAL_CONTROL.search(text) else text)
    return lines, truncated


def _summary(lines: list[str], offset: int, finished: int) -> BuildSummary:
    named: dict[str, tuple[str, ...]] = {}
    not_processed = None
    for text in lines[offset + 1 : offset + 6]:
        detail = _SUMMARY_DETAIL.fullmatch(text)
        if detail is None:
            break
        count = int(detail["count"])
        if detail["blocked"] is not None:
            not_processed = count
            continue
        names = detail["names"].split()
        if len(names) == count == len(set(names)) and all(
            re.fullmatch(_NAME, name) for name in names
        ):
            named[detail["kind"]] = tuple(names)
    return BuildSummary(
        finished,
        offset + 1,
        named.get("failed"),
        named.get("aborted"),
        named.get("had stderr output"),
        named.get("had test failures"),
        not_processed,
    )


def _source(
    root: Path,
    files: set[str],
    package_root: str | None,
    reported: str,
    line: int,
    column: int | None,
) -> BuildSource | None:
    path = PurePosixPath(reported)
    if not path.parts or "\\" in reported or ".." in path.parts:
        return None
    if path.is_absolute():
        if not path.is_relative_to(root):
            return None
        path = path.relative_to(root)
        candidates = {path.as_posix()}
    else:
        candidates = {path.as_posix()}
        if package_root is not None:
            candidates.add((PurePosixPath(package_root) / path).as_posix())
    matches = candidates & files
    return BuildSource(matches.pop(), line, column) if len(matches) == 1 else None


def _diagnostic(
    root: Path,
    files: set[str],
    package_roots: dict[str, str],
    package: str | None,
    lines: list[str],
    offset: int,
) -> BuildDiagnostic | None:
    compiler = _COMPILER.fullmatch(lines[offset])
    cmake = _CMAKE.fullmatch(lines[offset]) if compiler is None else None
    match = compiler or cmake
    if match is None:
        return None
    tool: Literal["compiler", "cmake"] = "compiler" if compiler else "cmake"
    level = match["severity"].lower()
    severity: Severity = (
        "note" if level == "note" else "warning" if level == "warning" else "error"
    )
    column = int(compiler["column"]) if compiler and compiler["column"] else None
    if compiler:
        message = compiler["message"]
    else:
        body = []
        for text in lines[offset + 1 : offset + 9]:
            if not text.startswith(("  ", "\t")) or not text.strip():
                break
            body.append(text.strip())
        message = (
            " ".join(body) or f"CMake {level} at {match['command'] or 'this location'}"
        )
    return BuildDiagnostic(
        tool,
        severity,
        message[:512],
        offset + 1,
        package,
        _source(
            root,
            files,
            package_roots.get(package or ""),
            match["path"],
            int(match["line"]),
            column,
        ),
    )


def read_colcon_log(workspace: WorkspaceScan, path: Path) -> BuildLogReport:
    """Extract directly observed colcon events and source-backed diagnostics."""
    lines, truncated = _lines(workspace, path)
    owners = Counter(package.name for package in workspace.packages)
    roots = {
        package.name: package.path
        for package in workspace.packages
        if owners[package.name] == 1
    }
    files = {entry.path for entry in workspace.files}
    packages: dict[str, BuildPackage] = {}
    diagnostics: list[BuildDiagnostic] = []
    summary = None
    section = None
    for index, line in enumerate(lines):
        if block := _SECTION.fullmatch(line):
            section = block["package"]
            continue
        if line == "---":
            section = None
            continue
        if section is None:
            if start := _START.fullmatch(line):
                event = BuildPackage(start["package"], "started", index + 1)
            elif end := _END.fullmatch(line):
                state = _STATES[end["state"]]
                exit_code = int(end["exit"]) if end["exit"] else None
                event = BuildPackage(end["package"], state, index + 1, exit_code)
            else:
                event = None
            if event is not None:
                if len(packages) < _MAX_RESULTS or event.name in packages:
                    packages[event.name] = event
                else:
                    truncated = True
                continue
            if heading := _SUMMARY.fullmatch(line):
                if summary is not None:
                    raise ValueError("Select a log from one colcon invocation")
                summary = _summary(lines, index, int(heading["count"]))
                continue
        if diagnostic := _diagnostic(
            workspace.root, files, roots, section, lines, index
        ):
            if len(diagnostics) < _MAX_RESULTS:
                diagnostics.append(diagnostic)
            else:
                truncated = True
    return BuildLogReport(
        tuple(packages.values()), tuple(diagnostics), summary, truncated
    )
