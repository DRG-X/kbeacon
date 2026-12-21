import csv
import hashlib
import shutil
import struct
import subprocess
import sys
import zlib
from pathlib import Path
from types import SimpleNamespace

import duckdb
import pytest
from lens_bags import (
    BagError,
    BagIntegrityError,
    IndexCancelled,
    compare_bags,
    export_slice,
    index_bag,
    replay_bag,
)
from lens_bags.fields import numeric_fields
from lens_bags.flatline import FlatlineChecks
from lens_core.rules.context import RuleConfig
from mcap.opcode import Opcode

SECOND = 1_000_000_000
BASE = 1_700_000_000 * SECOND


@pytest.fixture(scope="module")
def generated(tmp_path_factory: pytest.TempPathFactory) -> Path:
    target = tmp_path_factory.mktemp("bags")
    generator = (
        Path(__file__).resolve().parents[3] / "fixtures" / "bags" / "generate.py"
    )
    subprocess.run([sys.executable, str(generator), str(target)], check=True)
    return target


@pytest.mark.parametrize("filename", ["sample.mcap", "sqlite", "sqlite/sqlite.db3"])
def test_summary_timeline_and_fields(
    generated: Path, tmp_path: Path, filename: str
) -> None:
    path = generated / filename
    originals = [path] if path.is_file() else sorted(path.iterdir())
    checksums = {
        item: hashlib.sha256(item.read_bytes()).hexdigest() for item in originals
    }

    progress = []
    bag = index_bag(path, tmp_path, on_progress=progress.append)
    result = bag.summary()
    assert (result.bag.start_ns, result.bag.end_ns, result.bag.duration_s) == (
        BASE,
        BASE + 6 * SECOND,
        6.0,
    )
    assert [(topic.name, topic.count) for topic in result.bag.topics] == [
        ("/reading", 4),
        ("/status", 1),
    ]
    reading = result.topics[0]
    assert reading.first_ns == BASE
    assert reading.last_ns == BASE + 5 * SECOND
    assert reading.rate_hz == pytest.approx(0.6)
    assert reading.gap_count == 1
    assert reading.header_count == 4
    assert reading.header_offset_mean_ms == pytest.approx(10.0)
    assert reading.recorded_qos[0].reliability == "best_effort"
    assert reading.recorded_qos[0].deadline_ms is None
    assert "float64 reading" in reading.schemas[0].definition

    density = bag.timeline(
        "/reading", start_ns=BASE, end_ns=BASE + 6 * SECOND, max_bins=3
    )
    assert [(item.start_ns, item.count) for item in density] == [
        (BASE, 3),
        (BASE + 2 * SECOND, 0),
        (BASE + 4 * SECOND, 1),
    ]
    points = bag.series("/reading:samples[1]", max_points=2)
    assert [(point.timestamp_ns, point.value) for point in points] == [
        (BASE + SECOND // 2, -4),
        (BASE + SECOND, 2),
    ]
    assert bag.gaps("/reading")[0].start_ns == BASE + SECOND
    assert progress[0].messages == 0
    assert progress[-1].messages == 5
    assert index_bag(path, tmp_path).summary() == result
    assert {
        item: hashlib.sha256(item.read_bytes()).hexdigest() for item in originals
    } == checksums


def test_cancelled_index_is_unpublished(generated: Path, tmp_path: Path) -> None:
    with pytest.raises(IndexCancelled):
        index_bag(generated / "sample.mcap", tmp_path, is_cancelled=lambda: True)
    assert list(tmp_path.rglob("*.duckdb")) == []


def test_cancel_after_streaming_messages_leaves_no_partial_index(
    generated: Path, tmp_path: Path
) -> None:
    progress = []
    with pytest.raises(IndexCancelled):
        index_bag(
            generated / "sample.mcap",
            tmp_path,
            on_progress=progress.append,
            is_cancelled=lambda: bool(progress and progress[-1].stage == "finalizing"),
        )
    assert progress[-1].messages == 5
    assert list(tmp_path.rglob("*.duckdb")) == []


def test_mcap_lz4_file_from_ros_writer(generated: Path, tmp_path: Path) -> None:
    bag = index_bag(generated / "lz4.mcap", tmp_path)
    one_point = bag.series("/status:data")
    assert len(one_point) == 1
    assert (one_point[0].timestamp_ns, one_point[0].value) == (BASE, 12.0)


def test_split_mcap_directory_indexes_every_source(
    generated: Path, tmp_path: Path
) -> None:
    split = tmp_path / "split"
    split.mkdir()
    shutil.copyfile(generated / "sample.mcap", split / "a.mcap")
    shutil.copyfile(generated / "lz4.mcap", split / "b.mcap")
    (split / "metadata.yaml").write_text(
        "rosbag2_bagfile_information:\n"
        "  storage_identifier: mcap\n"
        "  relative_file_paths: [a.mcap, b.mcap]\n"
        "  ros_distro: jazzy\n"
    )
    result = index_bag(split, tmp_path / "cache").summary()
    assert result.ros_distro == "jazzy"
    assert [(topic.name, topic.count) for topic in result.topics] == [
        ("/reading", 4),
        ("/status", 2),
    ]


@pytest.mark.parametrize("cut", [1, 8, 14, 34])
def test_truncated_mcap_fails_without_publishing(
    generated: Path, tmp_path: Path, cut: int
) -> None:
    invalid = tmp_path / "truncated.mcap"
    data = (generated / "sample.mcap").read_bytes()[:-cut]
    invalid.write_bytes(data)
    cache = tmp_path / "index"
    with pytest.raises(BagIntegrityError, match="BAG-010 · The MCAP file is truncated"):
        index_bag(invalid, cache)
    assert invalid.read_bytes() == data
    assert list(cache.rglob("*.duckdb")) == []


def test_corrupt_mcap_chunk_fails_without_publishing(
    generated: Path, tmp_path: Path
) -> None:
    data = bytearray((generated / "sample.mcap").read_bytes())
    offset = 8  # MCAP magic length
    while data[offset] != Opcode.CHUNK:
        record_size = struct.unpack_from("<Q", data, offset + 1)[0]
        offset += 9 + record_size
    # Skip the record header, start and end timestamps and uncompressed size.
    data[offset + 9 + 24] ^= 1
    invalid = tmp_path / "chunk.mcap"
    invalid.write_bytes(data)
    cache = tmp_path / "index"
    with pytest.raises(BagIntegrityError, match="BAG-010 · An MCAP chunk"):
        index_bag(invalid, cache)
    assert invalid.read_bytes() == data
    assert list(cache.rglob("*.duckdb")) == []


def test_partially_indexed_mcap_reports_integrity_issue_with_all_messages(
    generated: Path, tmp_path: Path
) -> None:
    data = bytearray((generated / "sample.mcap").read_bytes())
    chunks = 0
    indexes = []
    offset = 8
    while data[offset] != Opcode.FOOTER:
        opcode, size = struct.unpack_from("<BQ", data, offset)
        if opcode == Opcode.CHUNK:
            chunks += 1
        elif opcode == Opcode.CHUNK_INDEX:
            indexes.append(offset)
        offset += 9 + size
    assert len(indexes) == chunks > 1
    # Replace one index opcode with an unrecognized private record of the same size.
    data[indexes[-1]] = 0x80
    summary_start = struct.unpack_from("<Q", data, offset + 9)[0]
    crc_offset = offset + 9 + 16
    struct.pack_into("<I", data, crc_offset, zlib.crc32(data[summary_start:crc_offset]))
    path = tmp_path / "missing-index.mcap"
    path.write_bytes(data)
    cache = tmp_path / "index"
    healthy = index_bag(generated / "sample.mcap", cache)
    partial = index_bag(path, cache)
    assert not healthy.summary().issues
    assert sum(topic.count for topic in partial.summary().topics) == 5
    [issue] = [
        finding for finding in partial.findings() if finding.rule_id == "BAG-010"
    ]
    assert issue.evidence[0].payload["issues"] == [
        f"missing-index.mcap has {chunks} MCAP chunks and {chunks - 1} chunk indexes"
    ]


def test_corrupt_sqlite_and_missing_metadata_report_integrity_failure(
    generated: Path, tmp_path: Path
) -> None:
    recording = tmp_path / "recording"
    recording.mkdir()
    database = recording / "recording.db3"
    data = (generated / "sqlite" / "sqlite.db3").read_bytes()
    database.write_bytes(data[: len(data) // 2])
    cache = tmp_path / "index"
    with pytest.raises(
        BagIntegrityError, match="BAG-010 · The SQLite recording is corrupt"
    ):
        index_bag(database, cache)
    with pytest.raises(BagIntegrityError, match=r"BAG-010 · .* no metadata\.yaml"):
        index_bag(recording, cache)
    assert list(cache.rglob("*.duckdb")) == []


def test_split_storage_cannot_escape_bag(generated: Path, tmp_path: Path) -> None:
    external = generated / "sample.mcap"
    (tmp_path / "link.mcap").symlink_to(external)
    (tmp_path / "metadata.yaml").write_text(
        "rosbag2_bagfile_information:\n"
        "  storage_identifier: mcap\n"
        "  relative_file_paths: [link.mcap]\n"
    )
    with pytest.raises(BagError, match="Invalid split storage path"):
        index_bag(tmp_path, tmp_path / "cache")


@pytest.mark.parametrize("entry", ['"invalid\\0.mcap"', "cycle.mcap"])
def test_malformed_metadata_path_reports_a_bag_error(
    tmp_path: Path, entry: str
) -> None:
    (tmp_path / "cycle.mcap").symlink_to("cycle.mcap")
    (tmp_path / "metadata.yaml").write_text(
        "rosbag2_bagfile_information:\n"
        "  storage_identifier: mcap\n"
        f"  relative_file_paths: [{entry}]\n"
    )
    cache = tmp_path / "cache"
    with pytest.raises(BagError, match="Invalid split storage path"):
        index_bag(tmp_path, cache)
    assert not list(cache.rglob("*.duckdb"))


def test_comparison_relative_alignment_across_formats(
    generated: Path, tmp_path: Path
) -> None:
    baseline = index_bag(generated / "sample.mcap", tmp_path)
    candidate = index_bag(generated / "sqlite", tmp_path)
    result = compare_bags(baseline, candidate, fields=["/reading:reading"])
    assert result.alignment.mode == "relative"
    assert (result.alignment.start_ns, result.alignment.end_ns) == (0, 6 * SECOND + 1)
    reading, status = result.topics
    assert reading.topic == "/reading"
    assert reading.baseline == reading.candidate
    assert reading.baseline is not None
    assert (reading.baseline.messages, reading.baseline.gaps) == (4, 1)
    assert reading.baseline.rate_hz == pytest.approx(0.6)
    assert reading.rate_delta_hz == 0
    assert status.rate_delta_hz is None
    assert [
        (item.rule_id, item.baseline, item.candidate) for item in result.findings
    ] == [("BAG-001", 1, 1)]
    [signal] = result.signals
    assert signal.baseline == signal.candidate
    assert signal.baseline.minimum == -2
    assert signal.baseline.maximum == 4
    assert signal.baseline.mean == pytest.approx(1.5)
    assert signal.baseline.stddev == pytest.approx(2.29128784747792)


def test_comparison_event_alignment_preserves_unknown_values(
    generated: Path, tmp_path: Path
) -> None:
    baseline = index_bag(generated / "sample.mcap", tmp_path)
    candidate = index_bag(generated / "lz4.mcap", tmp_path)
    result = compare_bags(
        baseline,
        candidate,
        baseline_anchor_ns=BASE + SECOND,
        candidate_anchor_ns=BASE,
        fields=["/reading:reading"],
    )
    assert result.alignment.mode == "event"
    assert (result.alignment.start_ns, result.alignment.end_ns) == (0, 1)
    reading, status = result.topics
    assert reading.baseline is not None and reading.baseline.messages == 1
    assert reading.candidate is None and reading.messages_delta is None
    assert status.baseline is not None and status.baseline.messages == 0
    assert status.candidate is not None and status.candidate.messages == 1
    assert result.signals[0].candidate.count == 0
    assert result.signals[0].candidate.mean is None
    assert result.signals[0].candidate.issue is not None
    with pytest.raises(BagError, match="both event anchors"):
        compare_bags(baseline, candidate, baseline_anchor_ns=BASE)
    with pytest.raises(BagError, match="overlapping evidence"):
        compare_bags(baseline, candidate, start_ns=1)


@pytest.mark.parametrize("filename", ["sample.mcap", "sqlite"])
@pytest.mark.parametrize("suffix", ["csv", "parquet"])
def test_export_slices_preserve_time_and_source(
    generated: Path, tmp_path: Path, filename: str, suffix: str
) -> None:
    path = generated / filename
    original = path if path.is_file() else path / "sqlite.db3"
    before = hashlib.sha256(original.read_bytes()).digest()
    bag = index_bag(path, tmp_path)
    destination = tmp_path / f"slice.{suffix}"
    fields = ["/reading:samples[1]", "/status:data"]
    result = export_slice(
        bag,
        destination,
        fields=fields,
        start_ns=BASE + SECOND // 2,
        end_ns=BASE + 5 * SECOND,
    )
    assert result.rows == 2
    assert result.field_counts == {fields[0]: 2, fields[1]: 0}
    if suffix == "csv":
        with destination.open(newline="") as stream:
            header, *records = csv.reader(stream)
        assert header == ["timestamp_ns", "topic", *fields]
        assert records == [
            [str(BASE + SECOND // 2), "/reading", "-4.0", ""],
            [str(BASE + SECOND), "/reading", "2.0", ""],
        ]
    else:
        assert destination.read_bytes()[:4] == b"PAR1"
        with duckdb.connect() as db:
            rows = db.execute(
                "SELECT * FROM read_parquet(?)", [str(destination)]
            ).fetchall()
        assert rows == [
            (BASE + SECOND // 2, "/reading", -4.0, None),
            (BASE + SECOND, "/reading", 2.0, None),
        ]
    assert hashlib.sha256(original.read_bytes()).digest() == before
    with pytest.raises(FileExistsError):
        export_slice(bag, destination, fields=fields)


def test_export_is_atomic_on_decode_failure_and_cancel(
    generated: Path, tmp_path: Path
) -> None:
    bag = index_bag(generated / "sample.mcap", tmp_path)
    destination = tmp_path / "slice.csv"
    with pytest.raises(BagError, match="Cannot read numeric field"):
        export_slice(bag, destination, fields=["/reading:missing"])
    assert not destination.exists()
    with pytest.raises(IndexCancelled):
        export_slice(
            bag, destination, fields=["/reading:reading"], is_cancelled=lambda: True
        )
    assert not destination.exists()
    with pytest.raises(BagError, match="2-row limit"):
        export_slice(bag, destination, fields=["/reading:reading"], maximum_rows=2)
    assert not destination.exists()
    assert not list(tmp_path.glob(".roslens-export-*"))


@pytest.mark.parametrize("filename", ["sample.mcap", "sqlite"])
def test_replay_runs_live_rules_at_recorded_time(
    generated: Path, tmp_path: Path, filename: str
) -> None:
    bag = index_bag(generated / filename, tmp_path)
    frames = list(
        replay_bag(
            bag,
            start_ns=BASE,
            end_ns=BASE + 2 * SECOND,
            topics=["/reading"],
            settings=RuleConfig(expected_rates={"/reading": 10}),
            use_log_time_as_header_clock=True,
        )
    )
    assert [frame.timestamp_ns for frame in frames] == [
        BASE + SECOND,
        BASE + 2 * SECOND,
    ]
    first = frames[0]
    [topic] = first.snapshot.topics
    assert [item.window_s for item in topic.windows] == [1, 10, 60]
    assert topic.windows[0].msg_count == 2
    assert topic.windows[0].hz_avg == 2
    assert topic.stats is not None and topic.stats.latency_ms is not None
    assert topic.stats.latency_ms.p50 == pytest.approx(10)
    assert set(first.missing_evidence) >= {"endpoint_graph", "tf_history", "rosout"}
    [finding] = first.findings
    assert finding.rule_id == "PERF-001"
    assert finding.entities == ["/reading"]
    assert finding.evidence[-1].payload == {
        "bag_id": bag.bag_id,
        "topic": "/reading",
        "start_ns": BASE,
        "end_ns": BASE + SECOND - 1,
    }


def test_replay_leaves_unknown_clock_unmeasured_and_counts_reordered_messages(
    generated: Path, tmp_path: Path
) -> None:
    bag = index_bag(generated / "anomalies.mcap", tmp_path)
    frames = list(
        replay_bag(bag, start_ns=BASE, end_ns=BASE + 3 * SECOND, topics=["/timing"])
    )
    final = frames[-1]
    assert final.skipped_out_of_order == 2
    assert "header_clock" in final.missing_evidence
    [topic] = final.snapshot.topics
    assert topic.stats is not None
    assert topic.stats.msg_count == 1 and topic.stats.latency_ms is None
    assert final.findings == []


@pytest.mark.parametrize("suffix", [".mcap", "_sqlite"])
def test_existing_index_and_payload_diagnostic_fixtures(
    generated: Path, tmp_path: Path, suffix: str
) -> None:
    bag = index_bag(generated / f"anomalies{suffix}", tmp_path)
    findings = {(item.rule_id, tuple(item.entities)) for item in bag.findings()}
    assert {
        ("BAG-001", ("/dropout",)),
        ("BAG-002", ("/flow",)),
        ("BAG-003", ("/timing",)),
        ("BAG-004", ("/invalid",)),
        ("BAG-010", ("/corrupt",)),
    } <= findings
    with pytest.raises(BagError, match="Unable to decode /corrupt"):
        bag.series("/corrupt:data")


@pytest.mark.parametrize("suffix", [".mcap", "_sqlite"])
def test_header_offsets_and_order_keep_exact_recorded_ranges(
    generated: Path, tmp_path: Path, suffix: str
) -> None:
    bag = index_bag(generated / f"timestamp_offsets{suffix}", tmp_path)
    findings = {
        item.entities[0]: item.evidence[0].payload
        for item in bag.findings()
        if item.rule_id == "BAG-003"
    }
    assert set(findings) == {"/alternating", "/large_mean", "/header_order"}
    alternating = findings["/alternating"]
    assert alternating["mean_header_offset_ms"] == 0
    assert alternating["header_ahead_count"] == alternating["header_behind_count"] == 3
    assert alternating["min_anomalous_offset_ns"] == str(-(SECOND + 1))
    assert alternating["max_anomalous_offset_ns"] == str(SECOND + 1)
    assert alternating["reversed_timestamps"] == alternating["repeated_timestamps"] == 0
    assert alternating["reversed_header_timestamps"] == 2
    assert alternating["repeated_header_timestamps"] == 0
    assert alternating["start_ns"] == BASE + SECOND + 37
    assert alternating["end_ns"] == BASE + 6 * SECOND + 37
    assert alternating["header_offset_start_ns"] == str(BASE + SECOND + 37)
    assert alternating["header_offset_end_ns"] == str(BASE + 6 * SECOND + 37)
    large = findings["/large_mean"]
    assert large["mean_header_offset_ms"] == 1000
    assert large["start_ns"] == BASE + 37
    assert large["end_ns"] == BASE + SECOND + 37
    assert (
        large["header_offset_start_ns"]
        == large["header_offset_end_ns"]
        == str(BASE + SECOND + 37)
    )
    disorder = findings["/header_order"]
    assert disorder["reversed_timestamps"] == disorder["repeated_timestamps"] == 0
    assert disorder["reversed_header_timestamps"] == 1
    assert disorder["repeated_header_timestamps"] == 1
    assert disorder["start_ns"] == BASE + 2 * SECOND + 37
    assert disorder["end_ns"] == BASE + 6 * SECOND + 37
    assert disorder["header_order_start_ns"] == str(BASE + 2 * SECOND + 37)
    assert disorder["header_order_end_ns"] == str(BASE + 6 * SECOND + 37)
    assert "header_offset_start_ns" not in disorder


@pytest.mark.parametrize("suffix", [".mcap", "_sqlite"])
def test_log_errors_use_exact_log_time_and_bounded_windows(
    generated: Path, tmp_path: Path, suffix: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("lens_bags.index._LOG_ERRORS_PER_BATCH", 2)
    bag = index_bag(generated / f"rosout{suffix}", tmp_path)
    errors, truncated = bag.log_errors()
    first, last = BASE + SECOND + 37, BASE + 2 * SECOND + 38
    assert not truncated
    assert [
        (error.timestamp_ns, error.level, error.logger, error.message)
        for error in errors
    ] == [
        (first, "error", "drive.controller", "Lost motor feedback <drive>"),
        (first, "error", "drive.controller", "Failed status update"),
        (last, "fatal", "drive.controller", "Controller stopped"),
    ]
    assert bag.log_errors(end_ns=first) == ([], False)
    assert bag.log_errors(start_ns=first, end_ns=first + 1) == (errors[:2], False)
    assert bag.log_errors(start_ns=first + 1, limit=1) == (errors[-1:], False)
    assert bag.log_errors(limit=2) == (errors[:2], True)
    with pytest.raises(ValueError, match="start_ns < end_ns"):
        bag.log_errors(start_ns=first, end_ns=first)
    assert index_bag(generated / "sample.mcap", tmp_path).log_errors() == ([], False)


@pytest.mark.parametrize("suffix", [".mcap", "_sqlite"])
def test_incident_report_marks_log_errors_with_exact_timestamps(
    generated: Path, tmp_path: Path, suffix: str
) -> None:
    bag = index_bag(generated / f"rosout{suffix}", tmp_path)
    html = bag.report("html")
    markdown = bag.report("markdown")
    assert html.count("<circle") == 3
    first, last = BASE + SECOND + 37, BASE + 2 * SECOND + 38
    for rendered in (html, markdown):
        assert f"ERROR on /rosout · {first} ns" in rendered
        assert f"FATAL on /rosout · {last} ns" in rendered
        assert "drive.controller" not in rendered
        assert "Lost motor feedback" not in rendered


@pytest.mark.parametrize("suffix", [".mcap", "_sqlite"])
def test_script_generated_diagnostic_faults_and_healthy_controls(
    generated: Path, tmp_path: Path, suffix: str
) -> None:
    healthy = index_bag(generated / f"signals_healthy{suffix}", tmp_path)
    expected = {topic.name for topic in healthy.summary().topics}
    assert not healthy.findings(expected_topics=expected, use_sim_time=True)

    bag = index_bag(generated / f"signals_fault{suffix}", tmp_path)
    findings = bag.findings(expected_topics=expected, use_sim_time=True)
    by_condition = {
        (item.rule_id, item.evidence[0].payload.get("condition")): item
        for item in findings
    }
    assert set(by_condition) == {
        ("BAG-005", "covariance_growth"),
        ("BAG-005", "pose_speed"),
        ("BAG-006", "tf_parent_change"),
        ("BAG-006", "tf_stale"),
        ("BAG-007", "clock_jump"),
        ("BAG-008", "missing_expected_topic"),
        ("BAG-009", None),
    }
    assert len({item.id for item in findings}) == len(findings)
    assert by_condition[("BAG-005", "pose_speed")].evidence[0].payload[
        "speed_m_s"
    ] == pytest.approx(200.5)
    assert by_condition[("BAG-006", "tf_stale")].severity == "error"
    assert (
        by_condition[("BAG-006", "tf_stale")].evidence[0].payload["gap_ns"]
        == 2 * SECOND
    )
    assert by_condition[("BAG-008", "missing_expected_topic")].entities == ["/required"]
    size = by_condition[("BAG-009", None)]
    assert size.severity == "info"
    assert size.evidence[0].payload["start_ns"] == BASE + SECOND
    assert size.evidence[0].payload["outlier_count"] == 1


@pytest.mark.parametrize("suffix", [".mcap", "_sqlite"])
def test_static_and_dynamic_tf_parents_require_corroborating_recorded_times(
    generated: Path, tmp_path: Path, suffix: str
) -> None:
    healthy = index_bag(generated / f"tf_parents_healthy{suffix}", tmp_path)
    assert healthy.findings() == []
    fault = index_bag(generated / f"tf_parents_fault{suffix}", tmp_path)
    findings = fault.findings()
    assert {(item.rule_id, tuple(item.entities)) for item in findings} == {
        ("BAG-006", ("/robot/tf",)),
        ("BAG-006", ("/simultaneous/tf",)),
    }
    expected: dict[str, tuple[str, int, int]] = {
        "/robot/tf": ("/robot/tf_static", BASE + 37, BASE + SECOND // 10 + 39),
        "/simultaneous/tf": (
            "/simultaneous/tf_static",
            BASE + SECOND // 5 + 40,
            BASE + SECOND // 5 + 40,
        ),
    }
    for finding in findings:
        assert finding.severity == "error"
        topic = finding.entities[0]
        static_topic, start_ns, end_ns = expected[topic]
        assert finding.evidence[0].payload == {
            "condition": "tf_cross_topic_parent_conflict",
            "topic": topic,
            "child": "camera",
            "dynamic_parent": "odom",
            "static_topic": static_topic,
            "static_parent": "base_link",
            "start_ns": start_ns,
            "end_ns": end_ns,
        }


@pytest.mark.parametrize("suffix", [".mcap", "_sqlite"])
def test_stuck_fields_require_explicit_expected_variation(
    generated: Path, tmp_path: Path, suffix: str
) -> None:
    controls = {"expected_variation": ("/sequence:data",)}
    fault = index_bag(generated / f"flatline_fault{suffix}", tmp_path)
    healthy = index_bag(generated / f"flatline_healthy{suffix}", tmp_path)
    assert fault.findings() == []
    assert healthy.findings(**controls) == []
    [finding] = fault.findings(**controls)
    assert finding.rule_id == "BAG-004"
    assert finding.evidence[0].payload == {
        "topic": "/sequence",
        "start_ns": BASE + 4 * SECOND + 17,
        "end_ns": BASE + 10 * SECOND + 17,
        "condition": "constant_expected_variation",
        "field": "/sequence:data",
        "value": str(2**60 + 4),
        "sample_count": 7,
        "duration_ns": 6 * SECOND,
        "min_samples": 5,
        "min_duration_ns": 5 * SECOND,
    }
    assert "Expected signal stayed constant" in fault.report("markdown", **controls)


def test_stuck_field_segment_breaks_at_a_gap_and_unreadable_value() -> None:
    tracker = FlatlineChecks(numeric_fields(("/test:data",)), {"/test": SECOND})
    for index in (0, 1, 2, 6, 7, 8, 9, 10, 11, 12):
        value = float("nan") if index == 9 else 1
        tracker.observe("/test", index * SECOND, SimpleNamespace(data=value))
    assert list(tracker.matches()) == []


def test_cli_bag_reference_and_explicit_sim_time(
    generated: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    import json

    from lens_cli.main import main

    cache = str(tmp_path)
    sample = str(generated / "sample.mcap")
    assert main(["bag", "analyze", sample, "--cache", cache]) == 0
    assert "BAG-007" not in capsys.readouterr().out
    assert main(["bag", "analyze", sample, "--cache", cache, "--use-sim-time"]) == 0
    findings = json.loads(capsys.readouterr().out)
    clock = next(item for item in findings if item["rule_id"] == "BAG-007")
    assert clock["evidence"][0]["payload"]["condition"] == "missing_sim_clock"

    args = [
        str(generated / "signals_fault.mcap"),
        "--cache",
        cache,
        "--reference",
        str(generated / "signals_healthy.mcap"),
        "--expect-topic",
        "/also_required",
    ]
    assert main(["bag", "analyze", *args]) == 0
    findings = json.loads(capsys.readouterr().out)
    assert {
        item["entities"][0] for item in findings if item["rule_id"] == "BAG-008"
    } == {
        "/required",
        "/also_required",
    }
    assert main(["bag", "report", *args, "--format", "markdown"]) == 0
    assert "No messages for the expected topic /required" in capsys.readouterr().out
    assert main(["bag", "replay", sample, "--topic", "/reading", "--cache", cache]) == 0
    assert all(
        json.loads(line)["timestamp_ns"] > BASE
        for line in capsys.readouterr().out.splitlines()
    )
