"""Connect local commands to the application and relay ROS snapshots."""

import importlib.util
import json
import os
import shutil
import signal
import subprocess
import sys
from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from pathlib import Path
from threading import Condition, Thread
from urllib.error import HTTPError
from urllib.parse import urlencode, urlsplit, urlunsplit
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener

from lens_core.models import Snapshot
from lens_server.app import MAX_AGENT_MESSAGE, AgentFrame
from lens_server.control import MonitorCommand
from pydantic import ValidationError

DEFAULT_SERVER = "http://127.0.0.1:7777"
LOOPBACK = {"localhost", "127.0.0.1", "::1"}
_ROS_DISTRO_PACKAGES = "/usr/lib/python3/dist-packages"
_RECONNECT_MIN = 1.0
_RECONNECT_MAX = 4.0


class ConnectionFailure(Exception):
    """A ROS or server connection could not be established."""


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        # A redirect must never forward the server's bearer token to another origin.
        return None


def endpoint(base: str, path: str, *, websocket: bool = False) -> str:
    parsed = urlsplit(base)
    if (
        parsed.scheme not in {"http", "https"}
        or parsed.hostname is None
        or parsed.username is not None
        or parsed.password is not None
        or parsed.path not in {"", "/"}
        or parsed.query
        or parsed.fragment
    ):
        raise ValueError("Server URL must be an HTTP(S) origin")
    if parsed.scheme == "http" and parsed.hostname.lower() not in LOOPBACK:
        raise ValueError("Use HTTPS or a local SSH tunnel for a remote server")
    scheme = (
        {"http": "ws", "https": "wss"}[parsed.scheme] if websocket else parsed.scheme
    )
    return urlunsplit((scheme, parsed.netloc, path, "", ""))


class Api:
    def __init__(self, base: str = DEFAULT_SERVER, token: str | None = None) -> None:
        self.base = base
        self.token = token
        self.opener = build_opener(ProxyHandler({}), _NoRedirect())

    def request(
        self,
        path: str,
        *,
        source: str | None = None,
        method: str = "GET",
        body=None,
        query: Mapping[str, str] | None = None,
    ):
        url = endpoint(self.base, "/api/v1" + path)
        params = dict(query or ())
        if source is not None:
            params["source"] = source
        if params:
            url += "?" + urlencode(params)
        headers = {"Accept": "application/json"}
        if self.token:
            headers["Authorization"] = "Bearer " + self.token
        if body is not None:
            headers["Content-Type"] = "application/json"
        request = Request(
            url,
            method=method,
            headers=headers,
            data=json.dumps(body).encode() if body is not None else None,
        )
        try:
            with self.opener.open(request, timeout=10) as response:
                content = response.read(MAX_AGENT_MESSAGE + 1)
            if len(content) > MAX_AGENT_MESSAGE:
                raise ConnectionFailure(
                    "The server response exceeds the configured limit"
                )
            return json.loads(content)
        except HTTPError as exc:
            raise ConnectionFailure(
                f"Server returned HTTP {exc.code} for {path}"
            ) from exc
        except (OSError, ValueError) as exc:
            raise ConnectionFailure(f"Cannot read {path} from the Lens server") from exc

    def snapshot(self, source: str | None = None) -> Snapshot:
        return Snapshot.model_validate(self.request("/graph", source=source))


def load_snapshot(path: Path) -> Snapshot:
    with path.open("rb") as stream:
        data = stream.read(MAX_AGENT_MESSAGE + 1)
    if len(data) > MAX_AGENT_MESSAGE:
        raise ValueError("The snapshot exceeds the configured limit")
    return Snapshot.model_validate_json(data)


@contextmanager
def ros_process(
    source: str,
    *,
    window: float = 3.0,
    control: bool = False,
    once: bool = False,
    launch: list[str] | None = None,
) -> Iterator[subprocess.Popen]:
    if launch:
        args = list(launch)
    elif (
        importlib.util.find_spec("lens_agent") is not None
        and importlib.util.find_spec("rclpy") is not None
    ):
        module = "lens_agent.live"
        if (
            sys.prefix != sys.base_prefix == "/usr"
            and Path(_ROS_DISTRO_PACKAGES).is_dir()
        ):
            # Isolated installs such as pipx can see sourced ROS packages, but
            # generated message types also import dependencies from apt.
            args = [
                sys.executable,
                "-c",
                "import runpy, sys; sys.path.append(sys.argv.pop(1)); "
                "runpy.run_module(sys.argv.pop(1), run_name='__main__', alter_sys=True)",
                _ROS_DISTRO_PACKAGES,
                module,
            ]
        else:
            args = [sys.executable, "-m", module]
    else:
        ros2 = shutil.which("ros2")
        if ros2 is None:
            raise ConnectionFailure(
                "Source a matching ROS 2 environment before starting the observer"
            )
        args = [ros2, "run", "lens_agent", "live"]
    args.extend(["--source-id", source, "--discovery-seconds", str(window)])
    if control:
        args.append("--control-stdin")
    if once:
        args.append("--once")
    process = subprocess.Popen(
        args,
        stdout=subprocess.PIPE,
        stdin=subprocess.PIPE if control else None,
        start_new_session=True,
    )
    try:
        yield process
    finally:
        signal_ros(process)
        try:
            process.wait(timeout=3)
        except subprocess.TimeoutExpired:
            signal_ros(process, signal.SIGKILL)
            process.wait()
        if process.stdout is not None:
            process.stdout.close()
        if process.stdin is not None:
            process.stdin.close()


def signal_ros(
    process: subprocess.Popen, signum: signal.Signals = signal.SIGTERM
) -> None:
    # ros2 run starts a second process for the ament executable.
    if process.poll() is not None:
        return
    try:
        os.killpg(process.pid, signum)
    except ProcessLookupError:
        pass


def snapshots(process: subprocess.Popen) -> Iterator[Snapshot]:
    if process.stdout is None:
        return
    while raw := process.stdout.readline(MAX_AGENT_MESSAGE + 1):
        if len(raw) > MAX_AGENT_MESSAGE:
            raise ConnectionFailure("The ROS recorder emitted an oversized snapshot")
        try:
            yield Snapshot.model_validate_json(raw)
        except ValidationError as exc:
            raise ConnectionFailure(
                "The ROS recorder emitted an invalid snapshot"
            ) from exc
    if process.wait():
        raise ConnectionFailure("The ROS recorder exited before completing capture")


def write_controls(process: subprocess.Popen, commands: list[MonitorCommand]) -> None:
    if process.stdin is not None and commands:
        for item in commands:
            process.stdin.write(item.model_dump_json().encode() + b"\n")
        process.stdin.flush()


class _SnapshotFeed:
    """Keep the newest complete observation while the relay waits for the server."""

    def __init__(self) -> None:
        self._condition = Condition()
        self._latest: Snapshot | None = None
        self._connected = False
        self._ended = False
        self._error: Exception | None = None

    def read(self, process: subprocess.Popen) -> None:
        error = None
        try:
            for snapshot in snapshots(process):
                with self._condition:
                    self._condition.wait_for(
                        lambda: self._latest is None or not self._connected
                    )
                    self._latest = snapshot
                    self._condition.notify_all()
        except Exception as exc:
            error = exc
        finally:
            with self._condition:
                self._error = error
                self._ended = True
                self._condition.notify_all()

    def next(self) -> Snapshot | None:
        with self._condition:
            self._condition.wait_for(lambda: self._latest is not None or self._ended)
            if self._latest is None and self._error is not None:
                raise self._error
            snapshot, self._latest = self._latest, None
            self._condition.notify_all()
            return snapshot

    def connected(self, value: bool) -> None:
        with self._condition:
            self._connected = value
            self._condition.notify_all()

    def wait_to_retry(self, delay: float) -> None:
        with self._condition:
            self._condition.wait_for(lambda: self._ended, timeout=delay)


def relay(source: str, server: str, token: str) -> None:
    from websockets.exceptions import InvalidStatus, WebSocketException
    from websockets.sync.client import connect

    target = endpoint(server, "/ws/agent", websocket=True)
    feed = _SnapshotFeed()
    with ros_process(source, control=True) as process:
        reader = Thread(target=feed.read, args=(process,), daemon=True)
        reader.start()
        socket = None
        delay = _RECONNECT_MIN
        try:
            while (snapshot := feed.next()) is not None:
                frame = AgentFrame(
                    type="graph_snapshot",
                    schema_version=1,
                    agent_id=source,
                    snapshot=snapshot,
                )
                if snapshot.source_id != source:
                    raise ConnectionFailure("Recorder source identifier does not match")
                try:
                    if socket is None:
                        socket = connect(
                            target,
                            additional_headers={"Authorization": "Bearer " + token},
                            open_timeout=3,
                            close_timeout=1,
                            proxy=None,
                        )
                    socket.send(frame.model_dump_json())
                    response = socket.recv(timeout=3)
                except (OSError, WebSocketException) as exc:
                    if isinstance(exc, InvalidStatus):
                        status = exc.response.status_code
                        if 400 <= status < 500 and status not in {408, 429}:
                            raise ConnectionFailure(
                                f"Agent WebSocket rejected the connection (HTTP {status})"
                            ) from exc
                    feed.connected(False)
                    if socket is not None:
                        socket.close()
                        socket = None
                    if delay == _RECONNECT_MIN:
                        print(
                            "lens: Agent connection unavailable. Retrying.",
                            file=sys.stderr,
                        )
                    feed.wait_to_retry(delay)
                    delay = min(2 * delay, _RECONNECT_MAX)
                    continue
                try:
                    acknowledgement = json.loads(response)
                    if (
                        not isinstance(acknowledgement, dict)
                        or acknowledgement.get("type") != "snapshot.accepted"
                    ):
                        raise ValueError("expected a snapshot acknowledgement")
                    commands = [
                        MonitorCommand.model_validate(item)
                        for item in acknowledgement.get("commands", [])
                    ]
                except (TypeError, ValueError) as exc:
                    raise ConnectionFailure(
                        "Unexpected response from the agent WebSocket"
                    ) from exc
                write_controls(process, commands)
                feed.connected(True)
                delay = _RECONNECT_MIN
        finally:
            feed.connected(False)
            if socket is not None:
                socket.close()
