import os
import stat
from fnmatch import fnmatchcase
from pathlib import Path, PurePosixPath

SECRET_PATTERNS = (".env*", "*.pem", "*.key", "id_rsa*", "*secret*", ".git")


def is_denied_component(name: str) -> bool:
    return any(fnmatchcase(name.casefold(), pattern) for pattern in SECRET_PATTERNS)


def _open_beneath(root: Path, relative: PurePosixPath) -> int:
    no_follow = getattr(os, "O_NOFOLLOW", 0)
    read_flags = os.O_RDONLY | no_follow | getattr(os, "O_NONBLOCK", 0)
    if no_follow and os.open in os.supports_dir_fd:
        directory_flags = os.O_RDONLY | os.O_DIRECTORY | no_follow
        directory = os.open(root, directory_flags)
        try:
            for name in relative.parts[:-1]:
                child = os.open(name, directory_flags, dir_fd=directory)
                os.close(directory)
                directory = child
            return os.open(relative.name, read_flags, dir_fd=directory)
        finally:
            os.close(directory)

    path = root.joinpath(*relative.parts)
    if path.resolve(strict=True) != path or not stat.S_ISREG(path.lstat().st_mode):
        raise OSError("Workspace file is not a regular file under the root")
    return os.open(path, read_flags)


def read_workspace_file(root: Path, path: str, max_bytes: int) -> bytes:
    """Open a bounded, regular file under a resolved workspace root."""
    relative = PurePosixPath(path)
    if not relative.parts or relative.is_absolute() or "\\" in path:
        raise ValueError("A workspace-relative file path is required")
    if any(name == ".." or is_denied_component(name) for name in relative.parts):
        raise ValueError("Workspace path is outside the readable scope")

    descriptor = _open_beneath(root, relative)
    with os.fdopen(descriptor, "rb") as file:
        if not stat.S_ISREG(os.fstat(file.fileno()).st_mode):
            raise OSError("Workspace file is not a regular file")
        content = file.read(max_bytes + 1)
    if len(content) > max_bytes:
        raise ValueError(f"File exceeds the {max_bytes}-byte scan limit")
    return content
