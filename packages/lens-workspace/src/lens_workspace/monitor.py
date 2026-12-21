"""Coalesce local inventory changes into a revision after 300 ms of quiet."""

from os import fsdecode
from pathlib import Path
from threading import Lock
from time import monotonic

from watchdog.events import FileSystemEvent, FileSystemEventHandler
from watchdog.observers import Observer

from ._paths import is_denied_component
from .scanner import IGNORE_MARKERS, _file_kind, _should_descend


class WorkspaceMonitor(FileSystemEventHandler):
    def __init__(self, root: Path) -> None:
        self._root = root
        self._observer = Observer()
        self._lock = Lock()
        self._pending_at: float | None = None
        self._revision = 0

    def start(self) -> None:
        self._observer.schedule(self, str(self._root), recursive=True)
        self._observer.start()

    def close(self) -> None:
        self._observer.stop()
        if self._observer.is_alive():
            self._observer.join()

    def revision(self) -> int:
        with self._lock:
            if self._pending_at is not None and monotonic() - self._pending_at >= 0.300:
                self._revision += 1
                self._pending_at = None
            return self._revision

    def on_any_event(self, event: FileSystemEvent) -> None:
        if event.event_type not in {
            "created",
            "deleted",
            "modified",
            "moved",
            "closed",
        }:
            return
        if event.is_directory and event.event_type == "modified":
            return
        if self._relevant(event.src_path, event.is_directory) or (
            event.dest_path and self._relevant(event.dest_path, event.is_directory)
        ):
            with self._lock:
                self._pending_at = monotonic()

    def _relevant(self, path: str | bytes, directory: bool) -> bool:
        try:
            relative = Path(fsdecode(path)).relative_to(self._root)
        except ValueError:
            return False
        parent = Path(".")
        components = relative.parts if directory else relative.parts[:-1]
        for component in components:
            if not _should_descend(parent, component):
                return False
            parent /= component
        return directory or (
            not is_denied_component(relative.name)
            and (relative.name in IGNORE_MARKERS or _file_kind(relative) is not None)
        )
