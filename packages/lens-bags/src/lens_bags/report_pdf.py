"""Print a generated incident report using a network-isolated system Chromium."""

from __future__ import annotations

import json
import os
import shutil
import signal
import subprocess
import sys
import time
from base64 import b64decode
from collections.abc import Collection
from pathlib import Path
from selectors import EVENT_READ, EVENT_WRITE, BaseSelector, DefaultSelector
from tempfile import TemporaryDirectory
from typing import TYPE_CHECKING, Any

from lens_bags.reader import BagError

if TYPE_CHECKING:
    from lens_bags.index import IndexedBag

_MAX_HTML = 16 * 1024 * 1024
_MAX_PDF = 32 * 1024 * 1024
_PRINT_SECONDS = 30.0
_CHUNK = 65_536
_MAX_MESSAGE = 4 * _CHUNK

# Chromium's private DevTools pipe uses descriptors 3 and 4. The launcher
# remaps the two subprocess streams after entering the isolated namespace.
_PIPE_LAUNCHER = """\
import os
import resource
import socket
import sys
if socket.if_nameindex() != [(1, "lo")]:
    raise SystemExit("Expected a fresh network namespace")
limit = int(sys.argv[1])
_, hard_limit = resource.getrlimit(resource.RLIMIT_FSIZE)
if hard_limit != resource.RLIM_INFINITY:
    limit = min(limit, hard_limit)
resource.setrlimit(resource.RLIMIT_FSIZE, (limit, limit))
os.dup2(0, 3)
os.dup2(1, 4)
with open(os.devnull, "r+b") as null:
    os.dup2(null.fileno(), 0)
    os.dup2(null.fileno(), 1)
os.execv(sys.argv[2], sys.argv[2:])
"""


class _DevTools:
    def __init__(self, reader: int, writer: int) -> None:
        self.reader = reader
        self.writer = writer
        self.deadline = time.monotonic() + _PRINT_SECONDS
        self.buffer = bytearray()
        self.message_id = 0
        os.set_blocking(writer, False)

    def _wait(self, selector: BaseSelector) -> None:
        remaining = self.deadline - time.monotonic()
        if remaining <= 0 or not selector.select(remaining):
            raise BagError("Chromium exceeded the 30-second PDF rendering limit")

    def _write(self, message: dict[str, Any]) -> None:
        data = memoryview(
            json.dumps(message, ensure_ascii=False).encode("utf-8") + b"\0"
        )
        with DefaultSelector() as selector:
            selector.register(self.writer, EVENT_WRITE)
            while data:
                self._wait(selector)
                try:
                    sent = os.write(self.writer, data[:_CHUNK])
                except BlockingIOError:
                    continue
                data = data[sent:]

    def _read(self) -> dict[str, Any]:
        with DefaultSelector() as selector:
            selector.register(self.reader, EVENT_READ)
            while (separator := self.buffer.find(0)) < 0:
                self._wait(selector)
                chunk = os.read(self.reader, _CHUNK)
                if not chunk:
                    raise BagError(
                        "Chromium could not start inside the offline sandbox"
                    )
                self.buffer.extend(chunk)
                if len(self.buffer) > _MAX_MESSAGE:
                    raise BagError("Chromium exceeded the PDF response size limit")
        reply: dict[str, Any] = json.loads(self.buffer[:separator])
        del self.buffer[: separator + 1]
        return reply

    def call(
        self,
        method: str,
        params: dict[str, Any] | None = None,
        *,
        session: str | None = None,
    ) -> dict[str, Any]:
        self.message_id += 1
        message: dict[str, Any] = {
            "id": self.message_id,
            "method": method,
            "params": params or {},
        }
        if session is not None:
            message["sessionId"] = session
        self._write(message)
        while (reply := self._read()).get("id") != self.message_id:
            pass
        if "error" in reply:
            raise BagError(
                f"Chromium could not complete {method} for the incident report"
            )
        result: dict[str, Any] = reply["result"]
        return result

    def print_to(self, html: str, destination: Path) -> None:
        target = self.call("Target.createTarget", {"url": "about:blank"})["targetId"]
        session = self.call(
            "Target.attachToTarget", {"targetId": target, "flatten": True}
        )["sessionId"]
        frame = self.call("Page.getFrameTree", session=session)["frameTree"]["frame"][
            "id"
        ]
        self.call(
            "Page.setDocumentContent", {"frameId": frame, "html": html}, session=session
        )
        ready = self.call(
            "Runtime.evaluate",
            {
                "expression": "document.fonts.ready.then(() => true)",
                "awaitPromise": True,
            },
            session=session,
        )
        if "exceptionDetails" in ready:
            raise BagError("Chromium could not lay out the incident report")
        stream = self.call(
            "Page.printToPDF",
            {"printBackground": True, "transferMode": "ReturnAsStream"},
            session=session,
        )["stream"]
        with destination.open("x+b") as output:
            written = 0
            while True:
                chunk = self.call(
                    "IO.read", {"handle": stream, "size": _CHUNK}, session=session
                )
                content = chunk["data"]
                if content and not chunk.get("base64Encoded"):
                    raise BagError("Chromium returned an invalid PDF stream")
                binary = b64decode(content, validate=True)
                written += len(binary)
                if written > _MAX_PDF:
                    raise BagError("Incident report PDF exceeds the 32 MiB limit")
                output.write(binary)
                if chunk["eof"]:
                    break
            output.seek(0)
            if output.read(5) != b"%PDF-":
                raise BagError("Chromium returned an invalid PDF document")
            output.seek(max(0, written - 1024))
            if not output.read().rstrip().endswith(b"%%EOF"):
                raise BagError("Chromium returned an incomplete PDF document")
        self.call("IO.close", {"handle": stream}, session=session)


def _print_offline(
    unshare: str, chromium: str, html: str, rendered: Path, profile_root: Path
) -> None:
    runtime = profile_root / "runtime"
    runtime.mkdir(mode=0o700)
    # Pass only system program lookup, locale and fresh per-render directories.
    environment = {
        "PATH": os.environ.get("PATH", os.defpath),
        "HOME": str(profile_root),
        "TMPDIR": str(profile_root),
        "XDG_RUNTIME_DIR": str(runtime),
        "XDG_CACHE_HOME": str(profile_root / "cache"),
        "XDG_CONFIG_HOME": str(profile_root / "config"),
    }
    for name in ("LANG", "LANGUAGE", "LC_ALL", "LC_CTYPE", "LC_MESSAGES"):
        if name in os.environ:
            environment[name] = os.environ[name]
    command = [
        unshare,
        "--user",
        "--map-current-user",
        "--net",
        "--pid",
        "--fork",
        "--kill-child",
        "--mount-proc",
        "--",
        sys.executable,
        "-I",
        "-c",
        _PIPE_LAUNCHER,
        str(_MAX_PDF),
        chromium,
        "--headless",
        "--no-startup-window",
        "--remote-debugging-pipe",
        "--disable-background-networking",
        "--disable-dev-shm-usage",
        "--no-first-run",
        f"--user-data-dir={profile_root / 'profile'}",
    ]
    with subprocess.Popen(
        command,
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        start_new_session=True,
        env=environment,
    ) as browser:
        assert browser.stdout is not None and browser.stdin is not None
        try:
            _DevTools(browser.stdout.fileno(), browser.stdin.fileno()).print_to(
                html, rendered
            )
        except BagError:
            raise
        except (BrokenPipeError, KeyError, ValueError) as exc:
            raise BagError(
                "Chromium did not return a complete incident report PDF"
            ) from exc
        finally:
            # Namespace PID 1 and its subprocesses exit even on timeout or Ctrl+C.
            if browser.poll() is None:
                try:
                    os.killpg(browser.pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass


def export_pdf_report(
    bag: IndexedBag,
    destination: str | Path,
    *,
    expected_topics: Collection[str] = (),
    expected_variation: Collection[str] = (),
    use_sim_time: bool = False,
) -> None:
    """Export generated report HTML to a new PDF without replacing any file."""
    if sys.platform != "linux":
        raise BagError("Offline PDF reports require Linux and system Chromium")
    unshare = shutil.which("unshare")
    chromium = shutil.which("chromium") or shutil.which("chromium-browser")
    if unshare is None or chromium is None:
        raise BagError(
            "Install system Chromium and util-linux unshare to export PDF reports"
        )
    destination = Path(destination)
    if os.path.lexists(destination):
        raise BagError(f"PDF destination already exists: {destination}")
    html = bag.report(
        "html",
        expected_topics=expected_topics,
        expected_variation=expected_variation,
        use_sim_time=use_sim_time,
    )
    if len(html.encode("utf-8")) > _MAX_HTML:
        raise BagError("Incident report HTML exceeds the 16 MiB PDF input limit")
    # The profile must use a short path for Chromium's Unix domain socket.
    # Stage the rendered output next to its destination for atomic publication.
    with (
        TemporaryDirectory(
            prefix=".roslens-report-", dir=destination.parent
        ) as temporary,
        TemporaryDirectory(prefix="roslens-pdf-", dir="/tmp") as launch_directory,
    ):
        root = Path(temporary).resolve()
        rendered = root / "report.pdf"
        _print_offline(unshare, chromium, html, rendered, Path(launch_directory))
        os.link(rendered, destination)
