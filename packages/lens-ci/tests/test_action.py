"""Exercise the composite Action's shell against the installed CLI and retained captures."""

import json
import os
import subprocess
import sys
from pathlib import Path
from xml.etree import ElementTree

from lens_ci.capture import report_from_snapshots
from lens_ci.models import RunReport
from lens_core.models import Snapshot
from yaml import safe_load

ROOT = Path(__file__).resolve().parents[3]
SNAPSHOTS = ROOT / "fixtures/snapshots"


def test_action_captures_scenarios_and_preserves_the_regression_gate(
    tmp_path: Path,
) -> None:
    action = safe_load((ROOT / "packages/lens-ci/action.yml").read_text())
    compare, comment, gate = [step["run"] for step in action["runs"]["steps"]]
    healthy = SNAPSHOTS / "jazzy-fastrtps-healthy.json"
    baseline = tmp_path / "reviewed baseline.json"
    report = RunReport(
        runs=[
            report_from_snapshots(
                "baseline",
                [Snapshot.model_validate_json(healthy.read_bytes())],
            )
        ]
    )
    baseline.write_text(report.model_dump_json())
    scenario = tmp_path / "planned scenario.json"
    scenario.write_text(
        json.dumps(
            {
                "image": "ros:jazzy-ros-base",
                "argv": ["python3", "driver.py", "one argument ; echo sample"],
                "workspace": str(tmp_path),
                "duration": 0.15,
                "readiness_timeout": 10,
                "repetitions": 1,
            }
        )
    )

    for name, code in {
        "docker": """\
import json, os, sys, time
from pathlib import Path

if sys.argv[1] == 'create':
    assert '--network=none' in sys.argv
    assert sys.argv[-3:] == ['python3', 'driver.py', 'one argument ; echo sample']
elif sys.argv[1] == 'start':
    print(json.dumps(json.loads(Path(os.environ['FIXTURE_SNAPSHOT']).read_text())), flush=True)
    time.sleep(30)
else:
    assert sys.argv[1:3] == ['rm', '--force'], sys.argv
""",
        "gh": """\
import os, sys
from pathlib import Path

if sys.argv[1] == 'api':
    assert sys.argv[2] == 'repos/private/fixture/pulls/42'
    print(os.environ.get('PR_HEAD', 'private/fixture'))
    sys.exit(0)

expected = ['pr', 'comment', '42', '--repo', 'private/fixture', '--body-file']
assert sys.argv[1:-1] == expected, sys.argv
Path(os.environ['PROPOSED_COMMENT']).write_bytes(Path(sys.argv[-1]).read_bytes())
""",
    }.items():
        shim = tmp_path / name
        shim.write_text(f"#!{sys.executable}\n{code}")
        shim.chmod(0o700)

    output = tmp_path / "check outputs"
    result = tmp_path / "github outputs"
    proposed_comment = tmp_path / "proposed PR comment.md"
    environment = {
        **os.environ,
        "PATH": os.pathsep.join(
            (str(tmp_path), str(Path(sys.executable).parent), os.environ["PATH"])
        ),
        "ROSLENS_BASELINE": str(baseline),
        "ROSLENS_REPORT": "",
        "ROSLENS_SCENARIO": str(scenario),
        "ROSLENS_THRESHOLDS": "",
        "ROSLENS_OUTPUT_DIRECTORY": str(output),
        "GITHUB_OUTPUT": str(result),
        "GITHUB_REPOSITORY": "private/fixture",
        "ROSLENS_PR_NUMBER": "42",
        "PROPOSED_COMMENT": str(proposed_comment),
    }

    def run_step(script: str, **variables: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            ["bash", "--noprofile", "--norc", "-eo", "pipefail", "-c", script],
            env=environment | variables,
            capture_output=True,
            text=True,
            timeout=15,
            check=False,
        )

    for capture, exit_code in (
        (healthy, 0),
        (SNAPSHOTS / "jazzy-fastrtps-qos_001.json", 1),
    ):
        result.write_text("")
        comparison = run_step(compare, FIXTURE_SNAPSHOT=str(capture))
        assert comparison.returncode == 0, comparison.stderr
        assert result.read_text() == f"exit_code={exit_code}\n"
        assert run_step(comment, ROSLENS_PR_NUMBER="1/other").returncode != 0
        assert run_step(comment, PR_HEAD="fork/fixture").returncode != 0
        assert run_step(comment, PR_HEAD="").returncode != 0
        assert run_step(comment).returncode == 0
        assert proposed_comment.read_bytes() == (output / "report.md").read_bytes()
        assert run_step(gate, ROSLENS_EXIT_CODE=str(exit_code)).returncode == exit_code
        junit = ElementTree.parse(output / "report.junit.xml").getroot()
        sarif = json.loads((output / "report.sarif").read_bytes())
        findings = sarif["runs"][0]["results"]
        if exit_code == 1:
            assert int(junit.attrib["failures"]) >= 1
            assert any(finding["ruleId"] == "QOS-001" for finding in findings)
            assert "**Failed**" in proposed_comment.read_text()
            assert "(-15.0)" in proposed_comment.read_text()
        else:
            assert junit.attrib["failures"] == "0"
            assert not findings
            assert "**Passed**" in proposed_comment.read_text()

    assert run_step(compare, ROSLENS_REPORT=str(baseline)).returncode == 4
    assert run_step(compare, ROSLENS_SCENARIO="").returncode == 4
    result.write_text("")
    recorded = run_step(compare, ROSLENS_SCENARIO="", ROSLENS_REPORT=str(baseline))
    assert recorded.returncode == 0, recorded.stderr
    assert result.read_text() == "exit_code=0\n"
