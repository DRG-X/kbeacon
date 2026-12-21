"""Paired ground truths prevent target diagnoses from passive look-alikes."""

import json
from pathlib import Path

import pytest
import yaml
from lens_core.models import Snapshot
from lens_core.rules import evaluate_snapshot
from lens_core.rules.network import (
    DiscoveryPath,
    discovery_environment,
    discovery_report,
)

ROOT = Path(__file__).resolve().parents[3]


@pytest.mark.parametrize(
    ("rule_id", "ground_truth"),
    [
        (
            "QOS-007",
            lambda truth: bool(
                set(truth["published_sequences"]) - set(truth["target_sequences"])
            ),
        ),
        ("TIME-005", lambda truth: truth["publisher_clock_offset_ms"] != 0),
        (
            "NET-006",
            lambda truth: (
                truth["dds_interface"] == "wlan0" and truth["dds_retransmits"] > 0
            ),
        ),
        (
            "NET-007",
            lambda truth: (
                truth["expected_dds_interface"] != truth["observed_dds_interface"]
            ),
        ),
    ],
    ids=["QOS-007", "TIME-005", "NET-006", "NET-007"],
)
def test_withheld_evidence_distinguishes_the_labelled_fault_and_control(
    rule_id, ground_truth
):
    fixture = ROOT / "fixtures" / "ws_faults" / rule_id
    case = json.loads((fixture / "case.json").read_text(encoding="utf-8"))
    assert ground_truth(case["fault_ground_truth"])
    assert not ground_truth(case["control_ground_truth"])

    observable = case["observable"]
    snapshot = Snapshot.model_validate(observable["snapshot"], extra="forbid")
    findings = evaluate_snapshot(snapshot)
    assert rule_id not in {finding.rule_id for finding in findings}

    if "discovery" in observable:
        path = DiscoveryPath.model_validate(observable["discovery"])
        assert path.multicast_received and path.udp_received
        local = discovery_environment(
            {"ROS_DISTRO": snapshot.ros_distro, "RMW_IMPLEMENTATION": snapshot.rmw}
        )
        assert not discovery_report(local, local, path).findings

    if rule_id == "TIME-005":
        for label in ("fault_ground_truth", "control_ground_truth"):
            truth = case[label]
            expected_ms = (
                truth["acquisition_delay_ms"] - truth["publisher_clock_offset_ms"]
            )
            assert [topic.stats.latency_ms.p50 for topic in snapshot.topics] == [
                expected_ms,
                expected_ms,
            ]

    page = ROOT / "docs" / "rules" / f"{rule_id}.md"
    assert page.is_file()
    entry = ROOT / "kb" / "errors" / f"{rule_id.lower()}.yaml"
    knowledge = yaml.safe_load(entry.read_text(encoding="utf-8"))
    assert knowledge["related_rules"] == [rule_id]
    assert knowledge["patterns"] == []
