import importlib
from dataclasses import dataclass, field
from datetime import timezone
from pathlib import Path

import pytest
from lens_core.models import (
    MAX_DIAGNOSTIC_KEY,
    MAX_DIAGNOSTIC_MESSAGE,
    MAX_DIAGNOSTIC_NAME,
    MAX_DIAGNOSTIC_VALUE,
    MAX_DIAGNOSTIC_VALUES,
    MAX_DIAGNOSTICS_PER_TOPIC,
    DiagnosticStatus,
    Snapshot,
)
from pydantic import ValidationError


@dataclass
class KeyValue:
    key: str
    value: str


@dataclass
class Status:
    name: str
    level: int | bytes
    message: str
    hardware_id: str = "synthetic-hardware-identifier"
    values: list[KeyValue] = field(default_factory=list)


@dataclass
class Message:
    status: list[Status]


@pytest.fixture
def collector(monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[2] / "lens-agent"))
    return importlib.import_module("lens_agent.diagnostics").DiagnosticsCollector()


def test_latest_exact_names_are_retained_separately_and_expire(collector) -> None:
    assert collector.snapshot(0) == []
    collector.receive(
        "/diagnostics", Message([Status("Robot/Drive", b"\x02", "overload")]), 1
    )
    collector.receive(
        "/diagnostics_agg",
        Message([Status("Robot/Drive", b"\x03", "publisher stale")]),
        2,
    )
    collector.receive("/diagnostics", Message([Status("Robot/Drive", 0, "ready")]), 3)
    raw, aggregated = collector.snapshot(3)
    assert (raw.topic, raw.name, raw.level, raw.message) == (
        "/diagnostics",
        "Robot/Drive",
        "ok",
        "ready",
    )
    assert (aggregated.topic, aggregated.level) == ("/diagnostics_agg", "stale")
    assert raw.received_at.tzinfo == timezone.utc
    assert collector.snapshot(32) == [raw]
    assert collector.snapshot(33) == []


def test_status_payload_is_bounded_and_excludes_hardware_identifiers(collector) -> None:
    keys = [
        KeyValue("voltage", "x" * (MAX_DIAGNOSTIC_VALUE + 12)),
        KeyValue("Z" * (MAX_DIAGNOSTIC_KEY + 12), "value"),
        KeyValue("access key", "sample FakeCredential"),
        KeyValue("auth_token", "sample FakeToken"),
        KeyValue("Z" * (MAX_DIAGNOSTIC_KEY + 12) + " api-key", "sample FakeKey"),
        *[KeyValue(str(index), "0") for index in range(MAX_DIAGNOSTIC_VALUES)],
    ]
    collector.receive(
        "/diagnostics_agg",
        Message(
            [
                Status(
                    "long", b"\xff", "x" * (MAX_DIAGNOSTIC_MESSAGE + 9), values=keys
                ),
                Status("x" * (MAX_DIAGNOSTIC_NAME + 1), b"\x01", "overlong identity"),
                Status("   ", b"\x01", "empty identity"),
            ]
        ),
        1,
    )
    [entry] = collector.snapshot(1)
    assert entry.level == "unknown"
    assert len(entry.message) == MAX_DIAGNOSTIC_MESSAGE
    assert len(entry.values) == MAX_DIAGNOSTIC_VALUES
    assert len(entry.values[0].value) == MAX_DIAGNOSTIC_VALUE
    assert len(entry.values[1].key) == MAX_DIAGNOSTIC_KEY
    assert [item.value for item in entry.values[2:5]] == ["<redacted>"] * 3
    assert "Fake" not in entry.model_dump_json()
    assert "hardware" not in entry.model_dump_json()


def test_topic_limit_preserves_recent_independent_entries(collector) -> None:
    first = [
        Status(f"Group/{index}", 1, "too warm")
        for index in range(MAX_DIAGNOSTICS_PER_TOPIC + 1)
    ]
    collector.receive("/diagnostics", Message(first), 1)
    collector.receive("/diagnostics_agg", Message([Status("/Group", 2, "fault")]), 2)
    assert len(collector.snapshot(2)) == MAX_DIAGNOSTICS_PER_TOPIC + 1
    collector.receive(
        "/diagnostics", Message([Status("Group/0", b"\x01", "warmer")]), 3
    )
    collector.receive("/diagnostics", Message([Status("last arrival", 3, "stale")]), 4)
    observed = {(item.topic, item.name): item for item in collector.snapshot(4)}
    assert len(observed) == MAX_DIAGNOSTICS_PER_TOPIC + 1
    assert ("/diagnostics", "Group/1") not in observed
    assert observed["/diagnostics", "Group/0"].level == "warning"
    assert observed["/diagnostics_agg", "/Group"].level == "error"


def test_snapshot_default_and_diagnostic_wire_limits(collector) -> None:
    raw = {
        "source_id": "fixture",
        "ts": "2026-01-01T00:00:00Z",
        "ros_distro": "jazzy",
        "rmw": "rmw_fastrtps_cpp",
        "domain_id": 0,
    }
    assert Snapshot.model_validate(raw).diagnostics == []
    collector.receive("/diagnostics", Message([Status("Component", 3, "expired")]), 5)
    [entry] = collector.snapshot(5)
    snapshot = Snapshot.model_validate({**raw, "diagnostics": [entry.model_dump()]})
    assert Snapshot.model_validate_json(snapshot.model_dump_json()) == snapshot
    with pytest.raises(ValidationError):
        DiagnosticStatus.model_validate({**entry.model_dump(), "topic": "/external"})
    with pytest.raises(ValidationError):
        Snapshot.model_validate(
            {**raw, "diagnostics": [entry] * (2 * MAX_DIAGNOSTICS_PER_TOPIC + 1)}
        )
