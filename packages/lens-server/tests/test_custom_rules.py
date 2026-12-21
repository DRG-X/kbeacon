from datetime import timedelta
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from lens_cli.main import main
from lens_core.models import Snapshot, Topic, TopicStats
from lens_core.rules import Rule, evaluate_snapshot
from lens_core.rules.rule_files import load_custom_rules
from lens_server.app import create_app
from lens_server.store import SnapshotStore

FIXTURES = Path(__file__).resolve().parents[3] / "fixtures"
RULE_FILE = FIXTURES / "custom_rules/scan-rate.yaml"
SNAPSHOT_FILE = FIXTURES / "snapshots/jazzy-fastrtps-healthy.json"


def observed_scan(hz: float, *, enabled: bool = True) -> Snapshot:
    snapshot = Snapshot.model_validate_json(SNAPSHOT_FILE.read_bytes())
    snapshot.topics.append(
        Topic(
            name="/scan",
            types=["sensor_msgs/msg/LaserScan"],
            stats=TopicStats(
                topic="/scan",
                window_s=1,
                hz_avg=hz,
                hz_min=hz,
                hz_max=hz,
                jitter_cv=0,
                bw_bytes_s=1200,
                msg_count=8,
                last_msg_age_ms=4,
                monitor_mode="rate_only" if enabled else "on_demand",
            ),
        )
    )
    return snapshot


def test_custom_rule_uses_observed_topic_rate_and_shared_live_store(
    tmp_path: Path, capsys
) -> None:
    rules = load_custom_rules([RULE_FILE])
    observed = observed_scan(8.0)
    found = [
        item
        for item in evaluate_snapshot(observed, extra_rules=rules)
        if item.rule_id.startswith("CUSTOM-")
    ]
    assert len(found) == 1 and found[0].entities == ["/scan"]
    assert found[0].evidence[0].payload == {
        "metric": "topic_rate_hz",
        "measured": 8.0,
        "limit": 10.0,
        "compare": "below",
        "window_s": 1,
    }
    for snapshot in (observed_scan(10.0), observed_scan(0, enabled=False)):
        assert not any(
            item.rule_id == "CUSTOM-SCAN-RATE"
            for item in evaluate_snapshot(snapshot, extra_rules=rules)
        )

    path = tmp_path / "recorded.json"
    path.write_text(observed.model_dump_json(), encoding="utf-8")
    assert (
        main(
            [
                "doctor",
                "--snapshot",
                str(path),
                "--rule-file",
                str(RULE_FILE),
                "--fail-on",
                "warning",
            ]
        )
        == 1
    )
    assert "CUSTOM-SCAN-RATE" in capsys.readouterr().out

    store = SnapshotStore(extra_rules=rules)
    try:
        for index in range(3):
            store.record(
                observed.model_copy(
                    update={"ts": observed.ts + timedelta(seconds=index)}
                )
            )
        with TestClient(create_app(store=store)) as client:
            assert any(
                row["rule_id"] == "CUSTOM-SCAN-RATE"
                for row in client.get("/api/v1/findings").json()
            )
    finally:
        store.close()


@pytest.mark.parametrize(
    "replace",
    [
        ("version: 1", "version: true"),
        ("limit: 10", "limit: .inf"),
        ("limit: 10", "limit: 10\nlimit: 12"),
        ("limit: 10", "limit: &rate 10\nextra_field: *rate"),
        ("limit: 10", "limit: !!str 10"),
        ("topic: /scan", "topic: {value: /scan}"),
        ("id: CUSTOM-SCAN-RATE", "id: GRAPH-001"),
    ],
)
def test_custom_rule_files_reject_invalid_inputs(
    tmp_path: Path, replace: tuple[str, str]
) -> None:
    path = tmp_path / "invalid.yaml"
    path.write_text(RULE_FILE.read_text().replace(*replace), encoding="utf-8")
    with pytest.raises(ValueError, match="Invalid rule file"):
        load_custom_rules([path])


def test_trusted_python_rule_api_prevents_builtin_id_collision() -> None:
    rule = Rule("GRAPH-001", "connectivity", "info", ("LIVE",), lambda *_: [])
    with pytest.raises(ValueError, match="distinct from built-in"):
        evaluate_snapshot(observed_scan(8.0), extra_rules=(rule,))
