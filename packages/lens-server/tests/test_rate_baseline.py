from datetime import timedelta
from pathlib import Path

from lens_cli.main import main
from lens_core.models import Snapshot, TopicStats
from lens_core.rules import evaluate_snapshot
from lens_core.rules.rate_baseline import RateBaseline
from lens_server.store import SnapshotStore

FIXTURE = (
    Path(__file__).resolve().parents[3]
    / "fixtures/snapshots/jazzy-fastrtps-healthy.json"
)


def observed_rate() -> Snapshot:
    snapshot = Snapshot.model_validate_json(FIXTURE.read_bytes())
    topic = next(item for item in snapshot.topics if item.name == "/chatter")
    topic.stats = TopicStats(
        topic=topic.name,
        window_s=10,
        hz_avg=20,
        hz_min=19,
        hz_max=21,
        jitter_cv=0.02,
        bw_bytes_s=400,
        msg_count=200,
        last_msg_age_ms=0,
        monitor_mode="rate_only",
        periodic=True,
    )
    return snapshot


def test_rate_baseline_joins_publisher_and_drives_doctor_and_store(
    tmp_path, capsys
) -> None:
    ref = observed_rate()
    late = ref.model_copy(deep=True)
    late.ts += timedelta(seconds=20)
    stats = late.topics[0].stats
    assert stats is not None
    stats.hz_avg = 8
    baseline = RateBaseline(ref)

    assert baseline.settings(late).learned_rates == {"/chatter": 20}
    assert not baseline.settings(
        late.model_copy(update={"source_id": "elsewhere"})
    ).learned_rates
    partial = late.model_copy(deep=True)
    assert partial.topics[0].stats is not None
    partial.topics[0].stats.window_s = 2
    assert not baseline.settings(partial).learned_rates
    ambiguous = late.model_copy(deep=True)
    publisher = next(node for node in ambiguous.nodes if node.fqn == "/talker")
    endpoint = next(item for item in publisher.endpoints if item.topic == "/chatter")
    publisher.endpoints.append(endpoint.model_copy(update={"gid": "another-publisher"}))
    assert not baseline.settings(ambiguous).learned_rates

    assert not any(finding.rule_id == "PERF-001" for finding in evaluate_snapshot(late))
    reference = tmp_path / "reference.json"
    reference.write_text(ref.model_dump_json())
    observed = tmp_path / "observed.json"
    observed.write_text(late.model_dump_json())
    assert (
        main(
            [
                "doctor",
                "--snapshot",
                str(observed),
                "--rate-baseline",
                str(reference),
                "--fail-on",
                "warning",
            ]
        )
        == 1
    )
    assert "PERF-001" in capsys.readouterr().out

    store = SnapshotStore(rate_baseline=baseline)
    try:
        for offset in range(3):
            store.record(
                late.model_copy(update={"ts": late.ts + timedelta(seconds=offset)})
            )
        finding = next(
            item
            for item in store.findings(late.source_id)
            if item.rule_id == "PERF-001"
        )
        assert finding.evidence[0].payload == {
            "topic": "/chatter",
            "measured_hz": 8.0,
            "expected_hz": 20.0,
            "limit_hz": 14.0,
            "baseline": "learned",
            "window_s": 10.0,
        }
    finally:
        store.close()
