import json
import socket
import threading
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
import uvicorn
from fastapi.testclient import TestClient
from lens_core.diagnostics import health_report
from lens_core.models import Snapshot
from lens_server.app import AgentFrame, create_app
from lens_server.store import SnapshotStore
from websockets.exceptions import ConnectionClosedError, InvalidStatus
from websockets.sync.client import connect

FIXTURES = Path(__file__).resolve().parents[3] / "fixtures" / "snapshots"


def load(scenario: str) -> Snapshot:
    return Snapshot.model_validate_json(
        (FIXTURES / f"jazzy-fastrtps-{scenario}.json").read_bytes()
    )


def test_store_finding_hysteresis_persistence_and_out_of_order(tmp_path: Path) -> None:
    fault, healthy = load("qos_001"), load("healthy")
    origin = datetime(2026, 11, 28, tzinfo=timezone.utc)
    fault.source_id = healthy.source_id = "test"
    storage = tmp_path / "test.sqlite3"
    store = SnapshotStore(storage)
    for tick in range(3):
        event = fault.model_copy(update={"ts": origin + timedelta(seconds=tick)})
        assert store.record(event)
        assert not store.record(event)
        assert len([f for f in store.findings("test") if f.rule_id == "QOS-001"]) == (
            tick == 2
        )
    assert store.latest("test", at=origin) is not None
    store.close()
    store = SnapshotStore(storage)
    try:
        assert store.sources() == ["test"]
        assert any(f.rule_id == "QOS-001" for f in store.findings("test"))
        for tick in range(3, 8):
            assert store.record(
                healthy.model_copy(update={"ts": origin + timedelta(seconds=tick)})
            )
        assert not any(f.rule_id == "QOS-001" for f in store.findings("test"))
        assert any(
            f.rule_id == "QOS-001" and f.status == "resolved"
            for f in store.findings("test", include_resolved=True)
        )
    finally:
        store.close()


def test_real_agent_socket_requires_bearer_and_valid_source() -> None:
    observed = load("healthy")
    store = SnapshotStore()
    app = create_app(store=store, agent_token="test-agent-token")
    listener = socket.socket()
    listener.bind(("127.0.0.1", 0))
    port = listener.getsockname()[1]
    server = uvicorn.Server(uvicorn.Config(app, log_level="error"))
    worker = threading.Thread(target=server.run, kwargs={"sockets": [listener]})
    worker.start()
    try:
        deadline = time.monotonic() + 5
        while not server.started and worker.is_alive() and time.monotonic() < deadline:
            time.sleep(0.02)
        assert server.started
        url = f"ws://127.0.0.1:{port}/ws/agent"
        with pytest.raises(InvalidStatus) as error:
            with connect(url, proxy=None, open_timeout=3):
                pass
        assert error.value.response.status_code == 403
        headers = {"Authorization": "Bearer test-agent-token"}
        with connect(
            url, additional_headers=headers, proxy=None, open_timeout=3
        ) as relay:
            auth_frame = AgentFrame(
                type="graph_snapshot",
                schema_version=1,
                agent_id=observed.source_id,
                snapshot=observed,
            )
            relay.send(auth_frame.model_dump_json())
            assert json.loads(relay.recv(timeout=3)) == {"type": "snapshot.accepted"}
            assert store.latest() == observed
            relay.send(
                auth_frame.model_copy(update={"agent_id": "other"}).model_dump_json()
            )
            with pytest.raises(ConnectionClosedError) as rejected:
                relay.recv(timeout=3)
            assert rejected.value.rcvd is not None and rejected.value.rcvd.code == 1008
    finally:
        server.should_exit = True
        worker.join(timeout=5)
        listener.close()
        store.close()
    assert not worker.is_alive()


def test_acknowledgement_is_scoped_persistent_and_reversible(tmp_path: Path) -> None:
    fault, healthy = load("qos_001"), load("healthy")
    healthy.source_id = fault.source_id
    with_store = tmp_path / "findings.sqlite3"
    store = SnapshotStore(with_store)
    for offset in range(3):
        store.record(
            fault.model_copy(update={"ts": fault.ts + timedelta(seconds=offset)})
        )
    [finding] = [
        item for item in store.findings(fault.source_id) if item.rule_id == "QOS-001"
    ]
    route = f"/api/v1/findings/{finding.id}/acknowledgement"
    trusted = {"Origin": "http://testserver"}
    with TestClient(create_app(store=store)) as client:
        assert (
            client.post(
                route,
                json={"acknowledged": True},
                headers={"Origin": "https://example.invalid"},
            ).status_code
            == 403
        )
        response = client.post(route, json={"acknowledged": True}, headers=trusted)
        assert response.status_code == 200 and response.json()["status"] == "ack"
        assert (
            client.post(route, json={"acknowledged": True}, headers=trusted).json()
            == response.json()
        )
    store.close()

    store = SnapshotStore(with_store)
    try:
        assert store.record(
            fault.model_copy(update={"ts": fault.ts + timedelta(seconds=3)})
        )
        [updated] = [
            item
            for item in store.findings(fault.source_id)
            if item.rule_id == "QOS-001"
        ]
        assert updated.id == finding.id and updated.status == "ack"
        assert updated.occurrences == finding.occurrences + 1
        assert (
            health_report(fault, [updated]).score
            == health_report(fault, [finding]).score
        )
        assert (
            updated.first_seen == finding.first_seen
            and updated.severity == finding.severity
        )
        with TestClient(create_app(store=store)) as client:
            cleared = client.post(route, json={"acknowledged": False}, headers=trusted)
            assert cleared.status_code == 200 and cleared.json()["status"] == "open"
            assert (
                client.post(
                    route, json={"acknowledged": True}, headers=trusted
                ).status_code
                == 200
            )
            for offset in range(4, 9):
                assert store.record(
                    healthy.model_copy(
                        update={"ts": fault.ts + timedelta(seconds=offset)}
                    )
                )
            assert not any(
                item.id == finding.id for item in store.findings(fault.source_id)
            )
            assert any(
                item.id == finding.id and item.status == "resolved"
                for item in store.findings(fault.source_id, include_resolved=True)
            )
            assert (
                client.post(
                    route, json={"acknowledged": True}, headers=trusted
                ).status_code
                == 404
            )
    finally:
        store.close()


def test_monitor_requires_same_origin_and_queues_only_observed_topics() -> None:
    import asyncio

    from httpx import ASGITransport, AsyncClient
    from lens_server.control import CommandBroker

    broker = CommandBroker()
    app = create_app(snapshot=load("healthy"), commands=broker)

    async def request() -> None:
        async with AsyncClient(
            transport=ASGITransport(app=app), base_url="http://testserver"
        ) as client:
            body = {"mode": "field_sample", "fields": ["data"]}
            path = "/api/v1/topics/chatter/monitor"
            assert (
                await client.post(
                    path, headers={"Origin": "https://foreign.example"}, json=body
                )
            ).status_code == 403
            headers = {"Origin": "http://testserver"}
            assert (
                await client.post(
                    "/api/v1/topics/missing/monitor", headers=headers, json=body
                )
            ).status_code == 404
            assert (
                await client.post(
                    path,
                    headers=headers,
                    json={"mode": "field_sample", "fields": ["x..y"]},
                )
            ).status_code == 422
            ok = await client.post(path, headers=headers, json=body)
            assert ok.status_code == 202
            assert ok.json()["topic"] == "/chatter"

    asyncio.run(request())
    [command] = broker.take("healthy")
    assert command.fields == ["data"]
    assert not broker.take("healthy")


def test_log_signatures_open_across_drained_batches(tmp_path: Path) -> None:
    from lens_core.models import LogEntry

    event = load("healthy")
    origin = datetime(2026, 11, 28, tzinfo=timezone.utc)
    store = SnapshotStore(tmp_path / "logs.sqlite3")
    try:
        entry = LogEntry(
            ts=origin,
            node="listener",
            level="warning",
            message="incompatible QoS RELIABILITY",
        )
        for tick in range(3):
            source = event.model_copy(
                update={
                    "ts": origin + timedelta(seconds=tick),
                    "logs": [entry] if tick == 0 else [],
                }
            )
            assert store.record(source)
        assert any(item.rule_id == "LOG-001" for item in store.findings("healthy"))
        assert store.logs("healthy", level="warning") == [entry]
        assert store.logs("healthy", node="unrelated") == []
    finally:
        store.close()
