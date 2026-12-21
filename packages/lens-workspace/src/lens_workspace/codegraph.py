"""Extract source anchors and ROS call sites without importing workspace code."""

from dataclasses import dataclass
from hashlib import sha256
from typing import Literal

from lens_core.models import CodeEntity
from tree_sitter import Language, Parser
from tree_sitter_cpp import language as cpp_language
from tree_sitter_python import language as python_language

from . import _cpp, _python
from ._paths import read_workspace_file
from ._timer_publishers import TimerPublisher, timer_publishers
from .scanner import WorkspaceScan

MAX_SOURCE_BYTES = 2 * 1024 * 1024


@dataclass(frozen=True)
class CodeGraphIssue:
    path: str
    code: Literal["read_error", "partial_parse"]
    detail: str


@dataclass(frozen=True)
class CodeOwner:
    file: str
    line: int
    col: int
    scope: str


@dataclass(frozen=True)
class CodeGraph:
    entities: tuple[CodeEntity, ...]
    issues: tuple[CodeGraphIssue, ...]
    owners: tuple[CodeOwner, ...] = ()
    timer_publishers: tuple[TimerPublisher, ...] = ()


@dataclass(frozen=True)
class CodeFileAnalysis:
    digest: bytes
    graph: CodeGraph


def _extract_file(
    path: str, source: bytes, parser: Parser, *, python: bool
) -> CodeGraph:
    extractor = _python if python else _cpp
    root = parser.parse(source).root_node
    issues = (
        (CodeGraphIssue(path, "partial_parse", "Source contains syntax errors"),)
        if root.has_error
        else ()
    )
    entities: list[CodeEntity] = []
    owners: list[CodeOwner] = []
    for item, owner in extractor.extract(root, source, path):
        entities.append(item)
        if owner is not None:
            owners.append(CodeOwner(item.file, item.line, item.col, owner))
    timers = tuple(timer_publishers(source, path)) if python and not issues else ()
    return CodeGraph(tuple(entities), issues, tuple(owners), timers)


def extract_code_graph(
    workspace: WorkspaceScan, *, cache: dict[str, CodeFileAnalysis] | None = None
) -> CodeGraph:
    """Extract source evidence, reusing parses only when securely read bytes match."""
    python_parser = Parser(Language(python_language()))
    cpp_parser = Parser(Language(cpp_language()))
    entities: list[CodeEntity] = []
    issues: list[CodeGraphIssue] = []
    owners: list[CodeOwner] = []
    timers: list[TimerPublisher] = []
    current: dict[str, CodeFileAnalysis] = {}
    for file in workspace.files:
        if file.kind not in {"python", "cpp"}:
            continue
        try:
            source = read_workspace_file(workspace.root, file.path, MAX_SOURCE_BYTES)
            source.decode("utf-8")
        except (OSError, ValueError) as error:
            detail = error.strerror if isinstance(error, OSError) else str(error)
            issues.append(
                CodeGraphIssue(file.path, "read_error", detail or type(error).__name__)
            )
            continue

        previous = cache.get(file.path) if cache is not None else None
        digest = sha256(source).digest() if cache is not None else b""
        if previous is None or previous.digest != digest:
            python = file.kind == "python"
            parser = python_parser if python else cpp_parser
            parsed = _extract_file(file.path, source, parser, python=python)
        else:
            parsed = previous.graph
        if cache is not None:
            current[file.path] = CodeFileAnalysis(digest, parsed)
        entities.extend(parsed.entities)
        issues.extend(parsed.issues)
        owners.extend(parsed.owners)
        timers.extend(parsed.timer_publishers)

    if cache is not None:
        cache.clear()
        cache.update(current)

    return CodeGraph(
        tuple(
            sorted(
                entities, key=lambda item: (item.file, item.line, item.col, item.kind)
            )
        ),
        tuple(issues),
        tuple(owners),
        tuple(timers),
    )
