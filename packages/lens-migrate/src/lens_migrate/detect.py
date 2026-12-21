"""Detect migration inputs without loading or evaluating workspace code."""

import ast
import re
from bisect import bisect_right
from collections.abc import Iterator
from dataclasses import dataclass
from xml.parsers import expat

import tree_sitter_cpp
import yaml
from lens_workspace.scanner import DEPENDENCY_TAGS
from tree_sitter import Language, Node, Parser, Query, QueryCursor, Tree
from yaml.nodes import MappingNode, ScalarNode

CONDITIONAL_NODES = {"preproc_if", "preproc_ifdef", "preproc_elif", "preproc_else"}
DIRECTIVE_EXCLUSION = {
    "comment",
    "string_literal",
    "raw_string_literal",
    "char_literal",
    "preproc_arg",
}
_CONDITIONAL_DIRECTIVE = re.compile(
    rb"^[ \t]*(?:\#|%:)[ \t]*(if|ifdef|ifndef|endif)\b", re.MULTILINE
)
_CPP = Language(tree_sitter_cpp.language())
_CMAKE_TOKENS = re.compile(
    r"(?P<bracket>\#?\[(?P<level>=*)\[.*?(?:\](?P=level)\]|\Z))"
    r"|(?P<comment>\#[^\r\n]*)"
    r'|(?P<quote>"(?:\\.|[^"\\])*(?:"|\Z))'
    r'|(?P<paren>[()])|(?P<word>[^\s()#"\[]+)|(?P<other>\S)',
    re.DOTALL,
)
_PACKAGE_LOOKUPS = {
    "ament_index_python.packages.get_package_share_directory",
    "ament_index_python.packages.get_package_share_path",
    "launch_ros.substitutions.FindPackageShare",
}


@dataclass(frozen=True)
class Usage:
    syntax: str
    symbol: str
    line: int
    column: int
    span: tuple[int, int] | None = None
    conditional: bool = False


def parse_cpp(source: bytes) -> Tree:
    return Parser(_CPP).parse(source)


def _inside(node: Node | None, kinds: set[str]) -> bool:
    while node is not None:
        if node.type in kinds:
            return True
        node = node.parent
    return False


def _guard_offsets(source: bytes, root: Node) -> tuple[list[int], list[int]]:
    """Recover guard bounds when the parser cannot nest a preprocessor condition."""
    starts: list[int] = []
    ends: list[int] = []
    depth = 0
    for directive in _CONDITIONAL_DIRECTIVE.finditer(source):
        token = root.descendant_for_byte_range(directive.start(1), directive.end(1))
        if _inside(token, DIRECTIVE_EXCLUSION):
            continue
        if directive.group(1) == b"endif":
            if depth:
                depth -= 1
                if not depth:
                    ends.append(directive.end())
        else:
            if not depth:
                starts.append(directive.start())
            depth += 1
    if depth:
        ends.append(len(source))
    return starts, ends


def cpp_usages(tree: Tree, source: bytes, syntax: str, query: str) -> Iterator[Usage]:
    root = tree.root_node
    guard_starts, guard_ends = (
        _guard_offsets(source, root)
        if syntax == "cpp_include" and root.has_error
        else ([], [])
    )
    for node in QueryCursor(Query(_CPP, query)).captures(root).get("usage", []):
        if node.has_error:
            continue
        start, end = node.start_byte, node.end_byte
        location = node.start_point
        token = source[start:end].decode("utf-8")
        conditional = False
        span = None
        if syntax == "cpp_include":
            if not (
                token.startswith("<")
                and token.endswith(">")
                or token.startswith('"')
                and token.endswith('"')
            ):
                continue
            token = token[1:-1]
            span = (start + 1, end - 1)
            conditional = _inside(node.parent, CONDITIONAL_NODES) or (
                bisect_right(guard_starts, start) > bisect_right(guard_ends, start)
            )
        else:
            token = re.sub(r"\s*::\s*", "::", token)
        yield Usage(
            syntax, token, location.row + 1, location.column + 1, span, conditional
        )


def python_usages(source: str) -> Iterator[Usage]:
    tree = ast.parse(source)
    nodes = list(ast.walk(tree))
    imports_tf2 = any(
        isinstance(node, ast.ImportFrom)
        and node.level == 0
        and (node.module or "").split(".")[0] == "tf2_ros"
        or isinstance(node, ast.Import)
        and any(name.name.split(".")[0] == "tf2_ros" for name in node.names)
        for node in nodes
    )
    if imports_tf2:
        for node in nodes:
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute):
                yield Usage(
                    "python_tf2",
                    node.func.attr,
                    node.func.lineno,
                    node.func.col_offset + 1,
                )
    imports = {}
    for node in nodes:
        if isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
            for imported in node.names:
                imports[imported.asname or imported.name] = (
                    f"{node.module}.{imported.name}"
                )
        if isinstance(node, ast.Import):
            for imported in node.names:
                root = imported.name.split(".")[0]
                imports[imported.asname or root] = (
                    imported.name if imported.asname else root
                )
    for node in nodes:
        if not isinstance(node, ast.Call):
            continue
        names = []
        target = node.func
        while isinstance(target, ast.Attribute):
            names.append(target.attr)
            target = target.value
        if not isinstance(target, ast.Name) or target.id not in imports:
            continue
        name = ".".join([imports[target.id], *reversed(names)])
        package = (
            node.args[0]
            if node.args
            else next(
                (
                    arg.value
                    for arg in node.keywords
                    if arg.arg in {"package", "package_name"}
                ),
                None,
            )
        )
        if (
            name in _PACKAGE_LOOKUPS
            and isinstance(package, ast.Constant)
            and isinstance(package.value, str)
        ):
            yield Usage(
                "launch_package_lookup",
                package.value,
                package.lineno,
                package.col_offset + 1,
            )


def parameter_usages(source: str) -> Iterator[Usage]:
    """Locate literal node and ROS parameter keys without constructing YAML values."""
    pending = [
        (document, "") for document in yaml.compose_all(source, Loader=yaml.SafeLoader)
    ]
    visited: set[tuple[int, str]] = set()
    while pending:
        mapping, node = pending.pop()
        key_on_path = (id(mapping), node)
        if not isinstance(mapping, MappingNode) or key_on_path in visited:
            continue
        visited.add(key_on_path)
        for key, value in mapping.value:
            if not isinstance(key, ScalarNode) or not isinstance(value, MappingNode):
                continue
            if key.value != "ros__parameters":
                pending.append((value, key.value.rstrip("/").rsplit("/", 1)[-1]))
                continue
            if not node:
                continue
            for parameter, _ in value.value:
                if isinstance(parameter, ScalarNode):
                    mark = parameter.start_mark
                    yield Usage(
                        "ros_parameter",
                        f"{node}.{parameter.value}",
                        mark.line + 1,
                        mark.column + 1,
                    )


def cmake_usages(source: str) -> Iterator[Usage]:
    tokens = [
        match
        for match in _CMAKE_TOKENS.finditer(source)
        if not match.group().startswith("#")
    ]
    line_starts = [0, *(match.end() for match in re.finditer("\n", source))]
    depth = 0
    for index, token in enumerate(tokens):
        value = token.group()
        if token.lastgroup == "paren":
            depth = max(0, depth + (1 if value == "(" else -1))
            continue
        if (
            depth
            or token.lastgroup != "word"
            or index + 1 >= len(tokens)
            or tokens[index + 1].group() != "("
        ):
            continue
        command = value.lower()
        if command not in {"find_package", "ament_target_dependencies", "set"}:
            continue
        line = bisect_right(line_starts, token.start())
        column = token.start() - line_starts[line - 1] + 1
        if command == "ament_target_dependencies":
            yield Usage("cmake_command", command, line, column)
        elif index + 2 < len(tokens):
            argument = tokens[index + 2].group().strip('"')
            if command == "find_package":
                yield Usage("dependency", argument, line, column)
            elif argument == "CMAKE_CXX_STANDARD" and index + 3 < len(tokens):
                yield Usage(
                    "cmake_standard", tokens[index + 3].group().strip('"'), line, column
                )


def manifest_usages(source: bytes) -> list[Usage]:
    parser = expat.ParserCreate()
    depth = 0
    candidate: tuple[int, int, list[str]] | None = None
    results: list[Usage] = []

    def deny_doctype(*_args: object) -> None:
        raise ValueError("DOCTYPE declarations are disabled for migration manifests")

    def begin(name: str, _attributes: dict[str, str]) -> None:
        nonlocal depth, candidate
        depth += 1
        if depth == 2 and name in DEPENDENCY_TAGS:
            candidate = (parser.CurrentLineNumber, parser.CurrentColumnNumber + 1, [])
        elif depth > 2:
            candidate = None

    def text(value: str) -> None:
        if candidate is not None:
            candidate[2].append(value)

    def end(_name: str) -> None:
        nonlocal depth, candidate
        if depth == 2 and candidate is not None:
            line, column, values = candidate
            results.append(Usage("dependency", "".join(values).strip(), line, column))
            candidate = None
        depth -= 1

    parser.StartDoctypeDeclHandler = deny_doctype
    parser.StartElementHandler = begin
    parser.CharacterDataHandler = text
    parser.EndElementHandler = end
    parser.Parse(source, True)
    return results
