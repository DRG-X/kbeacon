from contextlib import contextmanager
from datetime import timedelta
from pathlib import Path
from queue import Queue
from types import SimpleNamespace

import pytest
from lens_cli import connection
from lens_core.models import Snapshot
from lens_server.app import AgentFrame
from websockets.datastructures import Headers
from websockets.exceptions import InvalidStatus
from websockets.http11 import Response

FIXTURE = (
    Path(__file__).resolve().parents[3]
    / "fixtures/snapshots/jazzy-fastrtps-healthy.json"
)


@pytest.fixture
def observations(monkeypatch):
    snapshot = Snapshot.model_validate_json(FIXTURE.read_bytes())
    queue: Queue[Snapshot | None] = Queue()
    queue.put(snapshot)

    @contextmanager
    def observe(*_args, **_kwargs):
        try:
            yield SimpleNamespace(stdin=None)
        finally:
            queue.put(None)

    def snapshots(_process):
        while (sample := queue.get(timeout=5)) is not None:
            yield sample

    monkeypatch.setattr(connection, "ros_process", observe)
    monkeypatch.setattr(connection, "snapshots", snapshots)
    monkeypatch.setattr(connection, "_RECONNECT_MIN", 0.015, raising=False)
    monkeypatch.setattr(connection, "_RECONNECT_MAX", 0.04, raising=False)
    return snapshot, queue


def test_relay_reconnects_with_the_latest_observation(monkeypatch, observations):
    snapshot, queue = observations
    received: list[Snapshot] = []
    attempts = 0

    class Server:
        def send(self, data):
            received.append(AgentFrame.model_validate_json(data).snapshot)

        def recv(self, *, timeout):
            assert timeout == 3
            queue.put(None)
            return '{"type":"snapshot.accepted"}'

        def close(self):
            pass

    def connect(url, **kwargs):
        nonlocal attempts
        attempts += 1
        assert url == "ws://127.0.0.1:7777/ws/agent"
        assert kwargs["additional_headers"] == {"Authorization": "Bearer fixture"}
        if attempts <= 4:
            for offset in (attempts * 2 - 1, attempts * 2):
                queue.put(
                    snapshot.model_copy(
                        update={"ts": snapshot.ts + timedelta(seconds=offset)}
                    )
                )
            raise ConnectionRefusedError("server temporarily unavailable")
        return Server()

    monkeypatch.setattr("websockets.sync.client.connect", connect)
    connection.relay(snapshot.source_id, connection.DEFAULT_SERVER, "fixture")
    [frame] = received
    assert attempts == 5
    assert frame.ts == snapshot.ts + timedelta(seconds=8)


def test_relay_reports_rejected_credentials(monkeypatch, observations):
    snapshot, _ = observations
    attempts = 0

    def connect(*_args, **_kwargs):
        nonlocal attempts
        attempts += 1
        raise InvalidStatus(Response(403, "Forbidden", Headers()))

    monkeypatch.setattr("websockets.sync.client.connect", connect)
    with pytest.raises(connection.ConnectionFailure, match="HTTP 403"):
        connection.relay(snapshot.source_id, connection.DEFAULT_SERVER, "fixture")
    assert attempts == 1
