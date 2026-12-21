"""Read-only planning for verified ROS 2 distribution changes."""

from collections.abc import Iterable, Iterator
from dataclasses import dataclass
from difflib import unified_diff
from pathlib import Path
from xml.parsers import expat

from lens_workspace import scan_workspace
from lens_workspace._paths import read_workspace_file
from lens_workspace.diagnostics import (
    WorkspaceDiagnostic,
    WorkspaceDiagnosticIssue,
    WorkspaceDiagnostics,
)
from lens_workspace.scanner import WorkspaceFile, WorkspaceScan
from yaml import YAMLError

from lens_migrate.catalogue import CatalogueEntry, Disposition, load_catalogue
from lens_migrate.detect import (
    Usage,
    cmake_usages,
    cpp_usages,
    manifest_usages,
    parameter_usages,
    parse_cpp,
    python_usages,
)

_MAX_SOURCE_BYTES = 2 * 1024 * 1024
_API_KINDS = {"header_rename", "removed_api", "python_api", "launch"}


@dataclass(frozen=True)
class Finding:
    rule_id: str
    title: str
    kind: str
    disposition: Disposition
    path: str
    package: str | None
    line: int
    column: int
    observed: str
    recommendation: str
    confidence: float
    source_url: str


@dataclass(frozen=True)
class DiffPreview:
    path: str
    package: str | None
    diff: str


@dataclass(frozen=True)
class PlanIssue:
    path: str
    detail: str


@dataclass(frozen=True)
class MigrationPlan:
    from_distro: str
    to_distro: str
    findings: tuple[Finding, ...]
    diffs: tuple[DiffPreview, ...]
    issues: tuple[PlanIssue, ...]


def _file_matches(
    item: WorkspaceFile, content: bytes, text: str, entries: tuple[CatalogueEntry, ...]
) -> Iterator[tuple[CatalogueEntry, Usage]]:
    if item.kind == "cpp":
        tree = parse_cpp(content)
        for entry in entries:
            for usage in cpp_usages(
                tree, content, entry.detect.syntax, entry.detect.query
            ):
                if usage.symbol in entry.detect.symbols:
                    yield entry, usage
        return
    if item.kind == "cmake":
        usages: Iterable[Usage] = cmake_usages(text)
    elif item.kind == "manifest":
        usages = manifest_usages(content)
    elif item.kind == "parameter_yaml_candidate":
        usages = parameter_usages(text)
    else:
        usages = python_usages(text)
    for usage in usages:
        for entry in entries:
            if (
                usage.syntax == entry.detect.syntax
                and usage.symbol in entry.detect.symbols
            ):
                yield entry, usage


def _source_lines(content: bytes) -> list[str]:
    lines = content.decode("utf-8").split("\n")
    return [line + "\n" for line in lines[:-1]] + (lines[-1:] if lines[-1] else [])


def _preview(path: str, content: bytes, updated: bytes) -> str:
    return "".join(
        line if line.endswith("\n") else line + "\n\\ No newline at end of file\n"
        for line in unified_diff(
            _source_lines(content),
            _source_lines(updated),
            fromfile=f"a/{path}",
            tofile=f"b/{path}",
        )
    )


def plan_migration(root: str | Path, from_distro: str, to_distro: str) -> MigrationPlan:
    """Scan identified workspace files and preview source-backed migration edits."""
    pair = (from_distro.strip().lower(), to_distro.strip().lower())
    entries = load_catalogue(*pair)
    return _plan(scan_workspace(root), pair, entries, preview_edits=True)


def plan_changes(
    root: Path, from_distro: str, to_distro: str
) -> tuple[MigrationPlan, dict[str, bytes], dict[str, bytes]]:
    """Collect proposed bytes and their recorded originals for an approval digest."""
    pair = (from_distro.strip().lower(), to_distro.strip().lower())
    replacements: dict[str, bytes] = {}
    originals: dict[str, bytes] = {}
    plan = _plan(
        scan_workspace(root),
        pair,
        load_catalogue(*pair),
        preview_edits=True,
        replacements=replacements,
        originals=originals,
    )
    return plan, replacements, originals


def workspace_deprecations(
    workspace: WorkspaceScan, from_distro: str, to_distro: str
) -> WorkspaceDiagnostics:
    """Map reviewed API uses to informational workspace diagnostics for an explicit distro pair."""
    pair = (from_distro.strip().lower(), to_distro.strip().lower())
    entries = tuple(
        entry for entry in load_catalogue(*pair) if entry.kind in _API_KINDS
    )
    plan = _plan(workspace, pair, entries, preview_edits=False)
    manifests = {package.path: package.manifest_path for package in workspace.packages}
    manifest_by_source = {
        item.path: manifests[item.package_path]
        for item in workspace.files
        if item.package_path is not None and item.package_path in manifests
    }
    return WorkspaceDiagnostics(
        tuple(
            WorkspaceDiagnostic(
                "DEP-012",
                f"{item.title}. {item.recommendation} [{item.rule_id}] {item.source_url}",
                item.path,
                item.line,
                item.column,
                manifest_by_source[item.path],
                severity="info",
            )
            for item in plan.findings
            if item.path in manifest_by_source
        ),
        tuple(
            WorkspaceDiagnosticIssue(
                path,
                "migration_read_error",
                "Could not check migration API references in this file.",
            )
            for path in sorted({issue.path for issue in plan.issues})
        ),
    )


def _plan(
    workspace: WorkspaceScan,
    pair: tuple[str, str],
    entries: tuple[CatalogueEntry, ...],
    *,
    preview_edits: bool,
    replacements: dict[str, bytes] | None = None,
    originals: dict[str, bytes] | None = None,
) -> MigrationPlan:
    packages = {package.path: package.name for package in workspace.packages}
    findings: list[Finding] = []
    diffs: list[DiffPreview] = []
    issues = [PlanIssue(issue.path, issue.detail) for issue in workspace.issues]
    for item in workspace.files:
        syntaxes: set[str]
        if item.kind == "cpp":
            syntaxes = {"cpp_include", "cpp_symbol"}
        elif item.kind == "cmake":
            syntaxes = {"cmake_command", "cmake_standard", "dependency"}
        elif item.kind == "manifest":
            syntaxes = {"dependency"}
        elif item.kind in {"python", "python_setup", "launch"} and item.path.endswith(
            ".py"
        ):
            syntaxes = {"python_tf2", "launch_package_lookup"}
        elif item.kind == "parameter_yaml_candidate":
            syntaxes = {"ros_parameter"}
        else:
            continue
        applicable = tuple(
            entry for entry in entries if entry.detect.syntax in syntaxes
        )
        if not applicable:
            continue
        if any(ord(character) < 32 or ord(character) == 127 for character in item.path):
            issues.append(
                PlanIssue(
                    item.path, "Control characters in path prevent a safe diff preview"
                )
            )
            continue
        try:
            content = read_workspace_file(workspace.root, item.path, _MAX_SOURCE_BYTES)
            matches = list(
                _file_matches(item, content, content.decode("utf-8"), applicable)
            )
        except UnicodeDecodeError:
            issues.append(PlanIssue(item.path, "Source is unavailable as UTF-8"))
            continue
        except (
            ValueError,
            OSError,
            SyntaxError,
            expat.ExpatError,
            YAMLError,
            RecursionError,
        ) as exc:
            failure = exc.strerror if isinstance(exc, OSError) else str(exc)
            issues.append(PlanIssue(item.path, failure or type(exc).__name__))
            continue
        package = (
            packages.get(item.package_path) if item.package_path is not None else None
        )
        edits: set[tuple[int, int, bytes]] = set()
        for entry, usage in matches:
            disposition = entry.disposition
            recommendation = entry.recommendation
            if disposition == "auto_fixable" and usage.conditional:
                disposition = "needs_review"
                recommendation = (
                    "This include is inside a conditional directive. Review each compatibility branch. "
                    + recommendation
                )
            if (
                preview_edits
                and disposition == "auto_fixable"
                and usage.span is not None
            ):
                start, end = usage.span
                edits.add(
                    (
                        start,
                        end,
                        entry.detect.replacements[usage.symbol].encode("utf-8"),
                    )
                )
            findings.append(
                Finding(
                    rule_id=entry.id,
                    title=entry.title,
                    kind=entry.kind,
                    disposition=disposition,
                    path=item.path,
                    package=package,
                    line=usage.line,
                    column=usage.column,
                    observed=usage.symbol,
                    recommendation=recommendation,
                    confidence=entry.confidence,
                    source_url=entry.source_url,
                )
            )
        if edits:
            ordered = sorted(edits)
            if any(first[1] > second[0] for first, second in zip(ordered, ordered[1:])):
                issues.append(
                    PlanIssue(item.path, "Overlapping migration edits require review")
                )
                continue
            updated = content
            for start, end, replacement in reversed(ordered):
                updated = updated[:start] + replacement + updated[end:]
            diffs.append(
                DiffPreview(item.path, package, _preview(item.path, content, updated))
            )
            if replacements is not None and originals is not None:
                replacements[item.path] = updated
                originals[item.path] = content
    findings.sort(key=lambda item: (item.path, item.line, item.column, item.rule_id))
    diffs.sort(key=lambda item: item.path)
    issues.sort(key=lambda item: (item.path, item.detail))
    return MigrationPlan(*pair, tuple(findings), tuple(diffs), tuple(issues))
