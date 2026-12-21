from pathlib import Path

import pytest
from lens_workspace import monitor
from watchdog.events import FileModifiedEvent


def test_workspace_revision_waits_for_quiet_relevant_changes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    now = 0.0
    monkeypatch.setattr(monitor, "monotonic", lambda: now)
    watcher = monitor.WorkspaceMonitor(tmp_path)
    source = FileModifiedEvent(str(tmp_path / "src" / "node.py"))
    watcher.on_any_event(source)
    now = 0.25
    watcher.on_any_event(source)
    now = 0.50
    assert watcher.revision() == 0
    for path in (tmp_path / "build" / "generated.py", tmp_path / ".env.py"):
        watcher.on_any_event(FileModifiedEvent(str(path)))
    now = 0.56
    assert watcher.revision() == 1
    now = 1.0
    assert watcher.revision() == 1
