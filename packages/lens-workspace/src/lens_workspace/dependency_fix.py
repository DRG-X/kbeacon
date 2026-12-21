"""Preview ROS manifest declarations from current static workspace evidence."""

from pathlib import PurePosixPath
from xml.parsers import expat

from ._paths import read_workspace_file
from .authoring import (
    PatchConflictError,
    PatchPreview,
    PatchSafetyError,
    preview_changes,
)
from .diagnostics import (
    _BUILTIN_ROS_PACKAGES,
    _MAX_CMAKE_BYTES,
    _commands,
    _project_diagnostics,
)
from .scanner import MAX_MANIFEST_BYTES, WorkspaceScan, _parse_manifest


def _insert_declarations(
    content: bytes, declarations: tuple[tuple[str, str], ...]
) -> bytes:
    parser = expat.ParserCreate()
    depth = 0
    first_child = insertion = None

    def start(name: str, _attrs: dict[str, str]) -> None:
        nonlocal depth, first_child, insertion
        if depth == 1:
            if first_child is None:
                first_child = parser.CurrentByteIndex
            if name == "export" and insertion is None:
                insertion = parser.CurrentByteIndex
        depth += 1

    def end(_name: str) -> None:
        nonlocal depth, insertion
        depth -= 1
        if depth == 0 and insertion is None:
            insertion = parser.CurrentByteIndex

    parser.StartElementHandler = start
    parser.EndElementHandler = end
    # The manifest was already parsed by the workspace scanner, which rejects DTDs.
    try:
        parser.Parse(content, True)
    except expat.ExpatError as exc:
        raise PatchSafetyError(
            "The manifest cannot be edited without reformatting"
        ) from exc
    if insertion is None or first_child is None:
        raise PatchSafetyError("The manifest has no insertion point for declarations")

    tags = [f"<{tag}>{name}</{tag}>".encode("ascii") for tag, name in declarations]
    line = content.rfind(b"\n", 0, insertion) + 1
    if content[line:insertion].strip(b" \t"):
        return content[:insertion] + b"".join(tags) + content[insertion:]

    child_line = content.rfind(b"\n", 0, first_child) + 1
    indent = content[child_line:first_child]
    if indent.strip(b" \t"):
        indent = b"  "
    ending = b"\r\n" if line >= 2 and content[line - 2 : line] == b"\r\n" else b"\n"
    return (
        content[:line]
        + b"".join(indent + tag + ending for tag in tags)
        + content[line:]
    )


def preview_dependency_fix(
    workspace: WorkspaceScan, code: str, source_path: str, line: int, col: int
) -> PatchPreview:
    """Re-diagnose an exact source anchor and stage its bounded manifest repair."""
    package = next(
        (
            item
            for item in workspace.packages
            if (PurePosixPath(item.path) / "CMakeLists.txt").as_posix() == source_path
            and item.build_type in {"ament_cmake", "ament_cmake_auto"}
        ),
        None,
    )
    if package is None:
        raise PatchConflictError(
            "The selected diagnostic is outside an active ament package"
        )
    manifest = read_workspace_file(
        workspace.root, package.manifest_path, MAX_MANIFEST_BYTES
    )
    source = read_workspace_file(workspace.root, source_path, _MAX_CMAKE_BYTES)
    try:
        observed = _parse_manifest(manifest, package.path, package.manifest_path)
        commands = tuple(_commands(source.decode("utf-8-sig")))
    except SyntaxError as exc:
        raise PatchConflictError(
            "The workspace source changed during diagnosis"
        ) from exc
    if observed != package:
        raise PatchConflictError("The package manifest changed during diagnosis")

    known = _BUILTIN_ROS_PACKAGES.union(item.name for item in workspace.packages)
    diagnostic = next(
        (
            item
            for item in _project_diagnostics(observed, source_path, commands, known)
            if (item.code, item.line, item.col) == (code, line, col)
        ),
        None,
    )
    if diagnostic is None or not diagnostic.repair:
        raise PatchConflictError(
            "The selected diagnostic has no current manifest repair"
        )

    result = _insert_declarations(manifest, diagnostic.repair)
    _parse_manifest(result, package.path, package.manifest_path)
    return preview_changes(
        workspace.root,
        {package.manifest_path: result},
        expected_files={package.manifest_path: manifest, source_path: source},
    )
