"""Plan and explicitly apply confined, byte-reversible workspace changes."""

import ast
import base64
import errno
import hashlib
import json
import os
import re
import stat
from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass, field
from difflib import unified_diff
from pathlib import Path, PurePosixPath
from secrets import compare_digest, token_hex

from lens_workspace._paths import is_denied_component

_MAX_FILE = 1024 * 1024
_MAX_PATCH = 16 * _MAX_FILE
_MAX_FILES = 100
_JOURNAL = "patch.json"
_TOKEN = re.compile(r"[0-9a-f]{32}\Z")


class PatchSafetyError(ValueError):
    """A proposed file or path cannot safely be handled."""


class PatchConflictError(ValueError):
    """Current workspace bytes differ from the explicitly reviewed state."""


class PatchRecoveryError(OSError):
    """Rollback failed and the durable backup must be preserved."""

    def __init__(self, token: str) -> None:
        self.token = token
        super().__init__(
            f"Patch rollback was incomplete. Preserve backup .lens/backups/{token}"
        )


@dataclass(frozen=True)
class _Version:
    content: bytes = field(repr=False)
    mode: int

    @property
    def digest(self) -> str:
        return hashlib.sha256(self.content).hexdigest()


@dataclass(frozen=True)
class FileChange:
    """A workspace-relative filename and its before and after content digests."""

    path: str
    before_sha256: str | None
    after_sha256: str | None


@dataclass(frozen=True)
class _Change:
    path: PurePosixPath
    before: _Version | None
    after: _Version | None

    def reverse(self) -> "_Change":
        return _Change(self.path, self.after, self.before)

    @property
    def summary(self) -> FileChange:
        return FileChange(
            self.path.as_posix(),
            self.before.digest if self.before is not None else None,
            self.after.digest if self.after is not None else None,
        )


@dataclass(frozen=True)
class PatchPreview:
    """Reviewable diff and digest binding the exact plan to a workspace."""

    root: Path
    digest: str
    diff: str
    files: tuple[FileChange, ...]
    _identity: tuple[int, int] = field(repr=False)
    _changes: tuple[_Change, ...] = field(repr=False)
    _guards: tuple[_Change, ...] = field(default=(), repr=False)


def _path(value: str) -> PurePosixPath:
    result = PurePosixPath(value)
    if (
        not result.parts
        or result.is_absolute()
        or result.as_posix() != value
        or any(character in value for character in "\\:\r\n\t\0")
        or any(
            name == ".." or name.casefold() == ".lens" or is_denied_component(name)
            for name in result.parts
        )
    ):
        raise PatchSafetyError(f"Path is outside the authoring scope: {value!r}")
    return result


def _identity(descriptor: int) -> tuple[int, int]:
    details = os.fstat(descriptor)
    return details.st_dev, details.st_ino


@contextmanager
def _workspace(root: Path, *, exclusive: bool) -> Iterator[int]:
    if not hasattr(os, "O_NOFOLLOW") or os.open not in os.supports_dir_fd:
        raise PatchSafetyError(
            "Patch transactions require POSIX directory-scoped file operations"
        )
    import fcntl

    descriptor = os.open(root, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        fcntl.flock(descriptor, fcntl.LOCK_EX if exclusive else fcntl.LOCK_SH)
        yield descriptor
    finally:
        os.close(descriptor)


@contextmanager
def _directory(
    root: int,
    parts: tuple[str, ...],
    *,
    created: dict[str, tuple[int, int]] | None = None,
    private: bool = False,
) -> Iterator[int]:
    directory = os.dup(root)
    flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
    try:
        for depth, name in enumerate(parts, 1):
            try:
                child = os.open(name, flags, dir_fd=directory)
            except FileNotFoundError:
                if created is None:
                    raise
                os.mkdir(name, mode=0o700 if private else 0o755, dir_fd=directory)
                child = os.open(name, flags, dir_fd=directory)
                created["/".join(parts[:depth])] = _identity(child)
            os.close(directory)
            directory = child
        yield directory
    finally:
        os.close(directory)


def _read_version(
    root: int, path: PurePosixPath, limit: int = _MAX_FILE
) -> _Version | None:
    try:
        with _directory(root, path.parts[:-1]) as directory:
            flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK
            descriptor = os.open(path.name, flags, dir_fd=directory)
            with os.fdopen(descriptor, "rb") as stream:
                details = os.fstat(stream.fileno())
                if (
                    not stat.S_ISREG(details.st_mode)
                    or details.st_nlink != 1
                    or details.st_mode & (stat.S_ISUID | stat.S_ISGID | stat.S_ISVTX)
                ):
                    raise PatchSafetyError(
                        f"Expected an ordinary unlinked-to file: {path}"
                    )
                content = stream.read(limit + 1)
    except FileNotFoundError:
        return None
    except OSError as exc:
        if exc.errno in (errno.ELOOP, errno.ENOTDIR):
            raise PatchSafetyError(
                f"A path component is a symlink or non-directory: {path}"
            ) from exc
        raise
    if len(content) > limit:
        raise PatchSafetyError(f"File exceeds the authoring size limit: {path}")
    return _Version(content, stat.S_IMODE(details.st_mode))


def _text(content: bytes, path: PurePosixPath) -> str:
    try:
        result = content.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise PatchSafetyError(f"Expected UTF-8 text: {path}") from exc
    if "\0" in result:
        raise PatchSafetyError(f"Expected UTF-8 text: {path}")
    return result


def _diff(change: _Change) -> str:
    name = change.path.as_posix()
    before = _text(change.before.content, change.path) if change.before else ""
    after = _text(change.after.content, change.path) if change.after else ""
    lines = unified_diff(
        before.splitlines(keepends=True),
        after.splitlines(keepends=True),
        fromfile=f"a/{name}" if change.before else "/dev/null",
        tofile=f"b/{name}" if change.after else "/dev/null",
    )
    head = f"diff --git a/{name} b/{name}\n"
    mode = ""
    if change.before is None and change.after is not None:
        mode = f"new file mode {stat.S_IFREG | change.after.mode:o}\n"
    if change.before is not None and change.after is None:
        mode = f"deleted file mode {stat.S_IFREG | change.before.mode:o}\n"
    return (
        head
        + mode
        + "".join(
            line if line.endswith("\n") else line + "\n\\ No newline at end of file\n"
            for line in lines
        )
    )


def _digest(
    root: Path,
    identity: tuple[int, int],
    changes: tuple[_Change, ...],
    guards: tuple[_Change, ...] = (),
) -> str:
    payload = [
        os.fsdecode(root),
        identity,
        [
            [
                change.path.as_posix(),
                _metadata(change.before),
                _metadata(change.after),
            ]
            for change in changes
        ],
    ]
    if guards:
        payload.append(
            [[guard.path.as_posix(), _metadata(guard.before)] for guard in guards]
        )
    return hashlib.sha256(
        json.dumps(payload, separators=(",", ":")).encode()
    ).hexdigest()


def _metadata(version: _Version | None) -> tuple[str, int] | None:
    return None if version is None else (version.digest, version.mode)


def preview_changes(
    root: str | Path,
    replacements: Mapping[str, bytes | None],
    *,
    expected_files: Mapping[str, bytes] | None = None,
    guard_unchanged: bool = False,
) -> PatchPreview:
    """Render a patch and optionally bind the source bytes used to produce it."""
    if len(replacements) > _MAX_FILES:
        raise PatchSafetyError(f"A patch may touch at most {_MAX_FILES} files")
    if expected_files is not None and len(expected_files) > _MAX_FILES:
        raise PatchSafetyError(
            f"A patch may verify at most {_MAX_FILES} evidence files"
        )
    workspace = Path(root).resolve(strict=True)
    changes: list[_Change] = []
    guards: list[_Change] = []
    size = 0
    with _workspace(workspace, exclusive=False) as descriptor:
        identity = _identity(descriptor)
        for filename, content in sorted((expected_files or {}).items()):
            path = _path(filename)
            observed = _read_version(descriptor, path)
            if observed is None or observed.content != content:
                raise PatchConflictError(f"Workspace file changed: {path}")
            guards.append(_Change(path, observed, observed))
            size += len(observed.content)
            if size > _MAX_PATCH:
                raise PatchSafetyError(
                    "Patch evidence exceeds the aggregate content limit"
                )
        for filename, content in sorted(replacements.items()):
            path = _path(filename)
            before = _read_version(descriptor, path)
            if content is not None:
                if not isinstance(content, bytes) or len(content) > _MAX_FILE:
                    raise PatchSafetyError(f"Expected bounded UTF-8 bytes: {path}")
                text = _text(content, path)
                if path.suffix == ".py":
                    try:
                        ast.parse(text.lstrip("\ufeff"), filename=path.as_posix())
                    except (SyntaxError, ValueError) as exc:
                        raise PatchSafetyError(
                            f"Invalid Python syntax: {path}"
                        ) from exc
            after = (
                None
                if content is None
                else _Version(content, before.mode if before else 0o644)
            )
            if before != after:
                size += sum(
                    len(version.content) for version in (before, after) if version
                )
                if size > _MAX_PATCH:
                    raise PatchSafetyError("Patch exceeds the aggregate content limit")
                changes.append(_Change(path, before, after))
            elif guard_unchanged and before is not None:
                size += len(before.content)
                if size > _MAX_PATCH:
                    raise PatchSafetyError("Patch exceeds the aggregate content limit")
                guards.append(_Change(path, before, before))
    if not changes:
        raise PatchSafetyError("The proposed patch has no file changes")
    paths = {change.path for change in changes}
    if any(any(parent in paths for parent in path.parents) for path in paths):
        raise PatchSafetyError(
            "A patch cannot target both a file and one of its descendants"
        )
    plan = tuple(changes)
    evidence = tuple(guards)
    return PatchPreview(
        workspace,
        _digest(workspace, identity, plan, evidence),
        "".join(_diff(change) for change in plan),
        tuple(change.summary for change in plan),
        identity,
        plan,
        evidence,
    )


def _publish(directory: int, name: str, version: _Version, *, replace: bool) -> None:
    temporary = ".lens-stage-" + token_hex(16)
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW
    descriptor = os.open(temporary, flags, 0o600, dir_fd=directory)
    try:
        with os.fdopen(descriptor, "wb") as stream:
            stream.write(version.content)
            stream.flush()
            os.fchmod(stream.fileno(), version.mode)
            os.fsync(stream.fileno())
        if replace:
            os.replace(temporary, name, src_dir_fd=directory, dst_dir_fd=directory)
        else:
            os.link(
                temporary,
                name,
                src_dir_fd=directory,
                dst_dir_fd=directory,
                follow_symlinks=False,
            )
    finally:
        try:
            os.unlink(temporary, dir_fd=directory)
        except FileNotFoundError:
            pass


def _write_version(
    root: int,
    path: PurePosixPath,
    expected: _Version | None,
    replacement: _Version | None,
    created: dict[str, tuple[int, int]],
) -> None:
    if _read_version(root, path) != expected:
        raise PatchConflictError(f"Workspace file changed: {path}")
    with _directory(root, path.parts[:-1], created=created) as directory:
        if replacement is None:
            os.unlink(path.name, dir_fd=directory)
        else:
            _publish(directory, path.name, replacement, replace=expected is not None)
        os.fsync(directory)


def _remove_created(root: int, created: Mapping[str, tuple[int, int]]) -> None:
    for name, identity in sorted(
        created.items(), key=lambda item: item[0].count("/"), reverse=True
    ):
        path = _path(name)
        try:
            with _directory(root, path.parts[:-1]) as directory:
                details = os.stat(path.name, dir_fd=directory, follow_symlinks=False)
                if (
                    stat.S_ISDIR(details.st_mode)
                    and (details.st_dev, details.st_ino) == identity
                ):
                    os.rmdir(path.name, dir_fd=directory)
        except OSError as exc:
            if exc.errno not in (
                errno.ENOENT,
                errno.ENOTEMPTY,
                errno.EEXIST,
                errno.ENOTDIR,
                errno.ELOOP,
            ):
                raise


def _require_expected(root: int, changes: tuple[_Change, ...]) -> None:
    for change in changes:
        if _read_version(root, change.path) != change.before:
            raise PatchConflictError(f"Workspace file changed: {change.path}")


def _write_all(
    root: int, changes: tuple[_Change, ...], token: str
) -> dict[str, tuple[int, int]]:
    created: dict[str, tuple[int, int]] = {}
    attempted: list[_Change] = []
    try:
        for change in changes:
            attempted.append(change)
            _write_version(root, change.path, change.before, change.after, created)
    except BaseException as error:
        failed = False
        for change in reversed(attempted):
            try:
                if _read_version(root, change.path) != change.before:
                    _write_version(
                        root, change.path, change.after, change.before, created
                    )
            except (ValueError, OSError):
                failed = True
        if failed:
            raise PatchRecoveryError(token) from error
        _remove_created(root, created)
        raise
    return created


def _journal(
    root: int,
    token: str,
    changes: tuple[_Change, ...],
    created: Mapping[str, tuple[int, int]],
    *,
    replace: bool,
) -> None:
    body = json.dumps(
        {
            "root": _identity(root),
            "created": dict(created),
            "files": [
                {
                    "path": change.path.as_posix(),
                    "before": None
                    if change.before is None
                    else {
                        "data": base64.b64encode(change.before.content).decode("ascii"),
                        "mode": change.before.mode,
                    },
                    "after": _metadata(change.after),
                }
                for change in changes
            ],
        },
        separators=(",", ":"),
    ).encode()
    with _directory(
        root, (".lens", "backups", token), created={}, private=True
    ) as directory:
        info = os.fstat(directory)
        if info.st_uid != os.getuid() or stat.S_IMODE(info.st_mode) != 0o700:
            raise PatchSafetyError(
                "Patch backup directory must be private to the current user"
            )
        _publish(directory, _JOURNAL, _Version(body, 0o600), replace=replace)
        os.fsync(directory)


def _forget(root: int, token: str) -> None:
    with _directory(root, (".lens", "backups")) as backups:
        with _directory(backups, (token,)) as journal:
            os.unlink(_JOURNAL, dir_fd=journal)
        os.rmdir(token, dir_fd=backups)


def apply_preview(preview: PatchPreview, *, expected_digest: str) -> str:
    """Apply the exact reviewed patch and return a one-time local undo token."""
    actual = _digest(preview.root, preview._identity, preview._changes, preview._guards)
    if not _TOKEN.fullmatch(expected_digest[:32]) or not compare_digest(
        expected_digest, actual
    ):
        raise PatchConflictError(
            "The patch approval digest does not match the reviewed plan"
        )
    with _workspace(preview.root, exclusive=True) as descriptor:
        if _identity(descriptor) != preview._identity:
            raise PatchConflictError("The workspace directory changed after review")
        _require_expected(descriptor, preview._guards)
        _require_expected(descriptor, preview._changes)
        token = token_hex(16)
        _journal(descriptor, token, preview._changes, {}, replace=False)
        try:
            created = _write_all(descriptor, preview._changes, token)
        except PatchRecoveryError:
            raise
        except BaseException:
            _forget(descriptor, token)
            raise
        try:
            _journal(descriptor, token, preview._changes, created, replace=True)
        except (ValueError, OSError) as error:
            raise PatchRecoveryError(token) from error
    return token


def _load_undo(
    root: int, token: str
) -> tuple[tuple[_Change, ...], dict[str, tuple[int, int]]]:
    backup = _read_version(
        root, PurePosixPath(".lens", "backups", token, _JOURNAL), 2 * _MAX_PATCH
    )
    if backup is None:
        raise PatchConflictError("The undo token is unknown or already used")
    if backup.mode != 0o600:
        raise PatchSafetyError("Patch backup file must be private to the current user")
    try:
        payload = json.loads(backup.content)
        if payload["root"] != list(_identity(root)):
            raise PatchConflictError("The undo token belongs to a different workspace")
        files = payload["files"]
        if not isinstance(files, list) or not 1 <= len(files) <= _MAX_FILES:
            raise PatchSafetyError("Invalid patch backup file list")
        changes = []
        paths: set[PurePosixPath] = set()
        for entry in files:
            path = _path(entry["path"])
            if path in paths:
                raise PatchSafetyError("Duplicate file in patch backup")
            paths.add(path)
            current = _read_version(root, path)
            expected = _metadata(current)
            if entry["after"] != (None if expected is None else list(expected)):
                raise PatchConflictError(
                    f"Workspace file changed since the patch was applied: {path}"
                )
            original = entry["before"]
            previous = None
            if original is not None:
                content = base64.b64decode(original["data"], validate=True)
                mode = original["mode"]
                if (
                    type(mode) is not int
                    or not 0 <= mode <= 0o777
                    or len(content) > _MAX_FILE
                ):
                    raise PatchSafetyError(
                        "Invalid byte content or mode in patch backup"
                    )
                previous = _Version(content, mode)
            changes.append(_Change(path, current, previous))
        created = {}
        for key, (device, inode) in payload["created"].items():
            path = _path(key)
            if not any(path in target.parents for target in paths):
                raise PatchSafetyError("Invalid created directory in patch backup")
            if type(device) is not int or type(inode) is not int:
                raise PatchSafetyError("Invalid directory identity in patch backup")
            created[path.as_posix()] = (device, inode)
    except (KeyError, TypeError, AttributeError, ValueError) as exc:
        if isinstance(exc, (PatchSafetyError, PatchConflictError)):
            raise
        raise PatchSafetyError("Invalid patch backup") from exc
    return tuple(changes), created


def undo_patch(root: str | Path, token: str) -> None:
    """Restore the exact original bytes if every affected file still matches the patch."""
    if not _TOKEN.fullmatch(token):
        raise PatchSafetyError("Invalid undo token")
    workspace = Path(root).resolve(strict=True)
    with _workspace(workspace, exclusive=True) as descriptor:
        changes, created = _load_undo(descriptor, token)
        _write_all(descriptor, changes, token)
        _remove_created(descriptor, created)
        _forget(descriptor, token)
