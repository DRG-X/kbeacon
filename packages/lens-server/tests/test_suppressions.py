import json
from datetime import timedelta
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from lens_cli.main import main
from lens_core.models import Snapshot
from lens_core.rules import evaluate_snapshot
from lens_server.app import create_app
from lens_server.store import SnapshotStore
from lens_server.suppressions import apply_suppressions, load_suppressions

FIXTURES = Path(__file__).resolve().parents[3] / "fixtures"
SNAPSHOT_PATH = FIXTURES / "snapshots/jazzy-fastrtps-qos_001.json"
POLICY = FIXTURES / "suppressions/ignore.yaml"


def test_suppression_matches_an_exact_entity_and_expires_at_its_timestamp() -> None:
    (policy,) = load_suppressions(POLICY)
    snapshot = Snapshot.model_validate_json(SNAPSHOT_PATH.read_bytes())
    finding = next(
        item for item in evaluate_snapshot(snapshot) if item.rule_id == "QOS-001"
    )
    unrelated = finding.model_copy(update={"entities": ["/fixture_qos_extra"]})
    acknowledged = finding.model_copy(update={"status": "ack"})
    muted, clear = apply_suppressions(
        [acknowledged, unrelated],
        (policy,),
        at=policy.expires_at - timedelta(microseconds=1),
    )
    assert clear == unrelated
    assert muted.status == "muted" and muted.id == acknowledged.id
    assert muted.evidence[:-1] == acknowledged.evidence
    assert muted.evidence[-1].payload == {
        "entity": "/fixture_qos",
        "reason": policy.reason,
        "expires_at": policy.expires_at.isoformat(),
    }
    assert apply_suppressions([acknowledged], (policy,), at=policy.expires_at) == [
        acknowledged
    ]


def test_opt_in_suppression_is_visible_but_leaves_the_stored_finding_intact(
    tmp_path: Path, capsys
) -> None:
    args = ["doctor", "--snapshot", str(SNAPSHOT_PATH), "--json"]
    assert main(args) == 1
    raw = json.loads(capsys.readouterr().out)
    assert main([*args, "--ignore-file", str(POLICY)]) == 0
    report = json.loads(capsys.readouterr().out)
    [muted] = [row for row in report["findings"] if row["rule_id"] == "QOS-001"]
    assert muted["status"] == "muted" and report["score"] > raw["score"]
    assert (
        main(
            [
                "doctor",
                "--snapshot",
                str(SNAPSHOT_PATH),
                "--ignore-file",
                str(POLICY),
                "--format",
                "sarif",
            ]
        )
        == 0
    )
    [sarif] = [
        row
        for row in json.loads(capsys.readouterr().out)["runs"][0]["results"]
        if row["ruleId"] == "QOS-001"
    ]
    assert sarif["suppressions"] == [{"kind": "external", "status": "accepted"}]

    snapshot = Snapshot.model_validate_json(SNAPSHOT_PATH.read_bytes())
    database = tmp_path / "storage.sqlite3"
    store = SnapshotStore(database, suppressions=load_suppressions(POLICY))
    try:
        for index in range(3):
            assert store.record(
                snapshot.model_copy(
                    update={"ts": snapshot.ts + timedelta(seconds=index)}
                )
            )
        with TestClient(create_app(store=store)) as client:
            items = client.get(
                "/api/v1/findings", params={"include_resolved": "true"}
            ).json()
            [view] = [item for item in items if item["rule_id"] == "QOS-001"]
            assert view["status"] == "muted"
            assert client.post("/api/v1/doctor/run").json()["score"] == report["score"]
            assert (
                client.post(
                    f"/api/v1/findings/{view['id']}/acknowledgement",
                    json={"acknowledged": True},
                    headers={"Origin": "http://testserver"},
                ).status_code
                == 404
            )
    finally:
        store.close()
    store = SnapshotStore(database)
    try:
        [stored] = [
            item
            for item in store.findings(snapshot.source_id)
            if item.rule_id == "QOS-001"
        ]
        assert stored.status == "open" and stored.id == muted["id"]
        assert len(stored.evidence) == len(muted["evidence"]) - 1
    finally:
        store.close()


@pytest.mark.parametrize(
    "replace",
    [
        ("version: 1", "version: true"),
        ("2030-01-02T00:00:00Z", "2030-01-02T00:00:00"),
        ("Temporary migration test using deliberately mismatched QoS.", "''"),
        (
            "2030-01-02T00:00:00Z",
            "2030-01-02T00:00:00Z\n    expires_at: 2030-01-03T00:00:00Z",
        ),
    ],
)
def test_suppression_file_requires_explicit_valid_entries(
    tmp_path: Path, replace: tuple[str, str]
) -> None:
    path = tmp_path / "bad.yaml"
    path.write_text(POLICY.read_text().replace(*replace), encoding="utf-8")
    with pytest.raises(ValueError, match="Invalid suppression file"):
        load_suppressions(path)
