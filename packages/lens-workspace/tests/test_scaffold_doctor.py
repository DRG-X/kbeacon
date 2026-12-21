from pathlib import Path

from lens_workspace.authoring_scaffold import ScaffoldSpec
from lens_workspace.scaffold_verify import _summarize

SNAPSHOTS = Path(__file__).resolve().parents[3] / "fixtures" / "snapshots"
STAGES = "[roslens] lint passed\n[roslens] build passed\n[roslens] test passed\n[roslens] smoke passed\n"


def _output(case: str) -> str:
    import json

    snapshot = json.loads(
        (SNAPSHOTS / f"jazzy-fastrtps-{case}.json").read_text(encoding="utf-8")
    )
    return STAGES + "[roslens] graph " + json.dumps(snapshot)


def test_doctor_verifies_a_matching_healthy_graph():
    result = _summarize(
        ScaffoldSpec("node_py", "listener"),
        "jazzy",
        "sha256:test",
        0,
        _output("healthy"),
    )
    assert result.passed
    assert result.stages == ("lint", "build", "test", "smoke", "doctor")
    assert not result.doctor_findings
    assert "found 0 error or critical findings" in result.log
    assert "[roslens] graph " not in result.log


def test_doctor_fails_for_an_observed_qos_error_or_a_mismatched_graph():
    output = _output("qos_001")
    failed = _summarize(
        ScaffoldSpec("node_py", "fixture_qos_publisher"),
        "jazzy",
        "sha256:test",
        0,
        output,
    )
    assert failed.stages == ("lint", "build", "test", "smoke")
    assert not failed.passed
    assert {finding.rule_id for finding in failed.doctor_findings} == {"QOS-001"}
    assert "found 1 error or critical findings" in failed.log
    missing = _summarize(
        ScaffoldSpec("node_py", "wrong_node"), "jazzy", "sha256:test", 0, output
    )
    assert not missing.passed
    assert not missing.doctor_findings
    assert "Doctor could not validate" in missing.log
