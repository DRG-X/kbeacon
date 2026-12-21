"""Verify private sample reports and optionally the comment posted by GitHub Actions."""

import argparse
import json
from pathlib import Path
from xml.etree import ElementTree

from lens_ci.models import RunReport


def verify(stage: Path, *, check_comment: bool = False) -> None:
    baseline = RunReport.model_validate_json((stage / "baseline.json").read_bytes())
    fault = RunReport.model_validate_json((stage / "fault/report.json").read_bytes())
    assert not any(
        finding.rule_id == "QOS-001"
        for run in baseline.runs
        for finding in run.findings
    )
    assert any(
        finding.rule_id == "QOS-001" and "/fixture_qos" in finding.entities
        for run in fault.runs
        for finding in run.findings
    )

    for case, success in (("healthy", True), ("fault", False)):
        sarif = json.loads((stage / case / "report.sarif").read_bytes())
        findings = sarif["runs"][0]["results"]
        junit = ElementTree.parse(stage / case / "report.junit.xml").getroot()
        markdown = (stage / case / "report.md").read_text()
        if success:
            assert not findings
            assert junit.attrib["failures"] == "0"
            assert "**Passed**" in markdown
        else:
            assert any(finding["ruleId"] == "QOS-001" for finding in findings)
            assert any("QOS-001" in (item.text or "") for item in junit.iter("failure"))
            assert "**Failed**" in markdown and "QOS-001" in markdown

    if check_comment:
        before = set(json.loads((stage / "comment-ids-before.json").read_bytes()))
        after = json.loads((stage / "comments-after.json").read_bytes())
        markdown = (stage / "fault/report.md").read_text().rstrip("\n")
        assert any(
            item["id"] not in before and item["body"].rstrip("\n") == markdown
            for item in after
        ), "The pull request has no new matching GitHub Actions bot comment"
        print(
            "Verified the new GitHub Actions bot comment matches the Markdown report."
        )

    print(
        "Verified the healthy pass and injected QOS-001 failure in SARIF, JUnit and Markdown."
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("stage", type=Path)
    parser.add_argument("--check-comment", action="store_true")
    args = parser.parse_args()
    verify(args.stage, check_comment=args.check_comment)
