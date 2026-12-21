"""Render one comparison for code scanning, test runners and reviews."""

import html
import json
import re
from urllib.parse import quote
from xml.etree import ElementTree

from lens_core.branding import PRODUCT_NAME
from lens_core.models import Finding, Severity

from lens_ci.models import Comparison, MetricCheck

SARIF_SCHEMA = (
    "https://docs.oasis-open.org/sarif/sarif/v2.1.0/os/schemas/sarif-schema-2.1.0.json"
)
LEVELS: dict[Severity, str] = {
    "critical": "error",
    "error": "error",
    "warning": "warning",
    "info": "note",
}
XML_INVALID = re.compile(r"[^\t\n\r\x20-\ud7ff\ue000-\ufffd\U00010000-\U0010ffff]")
MARKDOWN_SPECIAL = {ord(char): f"&#{ord(char)};" for char in "|`@\\*_[]~"}


def _number(value: float | None) -> str:
    return "Unavailable" if value is None else f"{value:.4g}"


def metric_message(check: MetricCheck) -> str:
    detail = f"{check.metric} for {check.entity}, baseline {_number(check.baseline)}, current {_number(check.current)}"
    if check.reason == "missing_measurement":
        return f"{detail}. The current report contains no matching measurement."
    if check.regression_pct is None:
        return f"{detail}. The increase exceeds the {check.limit_pct:g}% tolerance."
    return f"{detail}. Regression {check.regression_pct:.1f}%, tolerance {check.limit_pct:g}%."


def finding_message(finding: Finding) -> str:
    return f"{finding.rule_id} [{finding.severity}] {finding.title}. {finding.summary}"


def sarif(comparison: Comparison, report_name: str = "report.json") -> str:
    artifact = {
        "physicalLocation": {"artifactLocation": {"uri": quote(report_name, safe="/")}}
    }
    rules: dict[str, str] = {}
    results: list[dict[str, object]] = []
    for check in comparison.metrics:
        if not check.failed:
            continue
        rule_id = f"CI-{check.metric}"
        rules[rule_id] = f"Scenario threshold for {check.metric}"
        results.append(
            {
                "ruleId": rule_id,
                "level": "error",
                "message": {"text": metric_message(check)},
                "locations": [artifact],
            }
        )
    for finding in [*comparison.new_findings, *comparison.escalated_findings]:
        rules[finding.rule_id] = finding.title
        results.append(
            {
                "ruleId": finding.rule_id,
                "level": LEVELS[finding.severity],
                "message": {"text": finding_message(finding)},
                "locations": [artifact],
                "properties": {"findingId": finding.id, "entities": finding.entities},
            }
        )
    return (
        json.dumps(
            {
                "$schema": SARIF_SCHEMA,
                "version": "2.1.0",
                "runs": [
                    {
                        "tool": {
                            "driver": {
                                "name": PRODUCT_NAME,
                                "rules": [
                                    {
                                        "id": rule,
                                        "shortDescription": {"text": description},
                                    }
                                    for rule, description in sorted(rules.items())
                                ],
                            }
                        },
                        "results": results,
                    }
                ],
            },
            indent=2,
        )
        + "\n"
    )


def junit(comparison: Comparison) -> str:
    suite = ElementTree.Element("testsuite", name=f"{PRODUCT_NAME} scenario comparison")
    failures = 0
    for check in comparison.metrics:
        case = ElementTree.SubElement(
            suite,
            "testcase",
            classname=check.metric,
            name=XML_INVALID.sub("", check.entity),
        )
        if check.failed:
            failures += 1
            message = XML_INVALID.sub("", metric_message(check))
            ElementTree.SubElement(case, "failure", message=check.reason).text = message
    case = ElementTree.SubElement(
        suite, "testcase", classname="findings", name="new error findings"
    )
    if len(comparison.blocking_findings) > comparison.allowed_new_error_findings:
        failures += 1
        ElementTree.SubElement(
            case, "failure", message="Finding limit exceeded"
        ).text = "\n".join(
            XML_INVALID.sub("", finding_message(finding))
            for finding in comparison.blocking_findings
        )
    suite.set("tests", str(len(comparison.metrics) + 1))
    suite.set("failures", str(failures))
    suite.set("errors", "0")
    ElementTree.indent(suite)
    return ElementTree.tostring(suite, encoding="unicode", xml_declaration=True) + "\n"


def _cell(value: str) -> str:
    return html.escape(" ".join(value.splitlines())).translate(MARKDOWN_SPECIAL)


def _findings_lines(title: str, findings: list[Finding]) -> list[str]:
    if not findings:
        return []
    return [
        "",
        f"### {title}",
        "",
        *(f"- {_cell(finding_message(finding))}" for finding in findings),
    ]


def markdown(comparison: Comparison, *, digest: tuple[str, ...] = ()) -> str:
    status = "Passed" if comparison.passed else "Failed"
    delta = (
        "Unavailable"
        if comparison.health_delta is None
        else f"{comparison.health_delta:+.1f}"
    )
    lines = [
        f"## {PRODUCT_NAME} scenario comparison",
        "",
        f"**{status}**",
        "",
        f"Health score {_number(comparison.baseline_health)} → {_number(comparison.current_health)} ({delta})",
        "",
        f"New or newly severe errors {len(comparison.blocking_findings)}"
        f" / {comparison.allowed_new_error_findings} allowed",
    ]
    if digest:
        lines.extend(
            [
                "",
                "### AI-selected evidence",
                "",
                *(f"- {_cell(item)}" for item in digest),
            ]
        )
    if comparison.metrics:
        lines.extend(
            [
                "",
                "### Performance",
                "",
                "| Metric | Entity | Baseline | Current | Regression | Tolerance | Result |",
                "| --- | --- | ---: | ---: | ---: | ---: | --- |",
            ]
        )
        for check in comparison.metrics:
            regression = (
                "Unavailable"
                if check.regression_pct is None
                else f"{check.regression_pct:.1f}%"
            )
            outcome = check.reason.replace("_", " ").capitalize()
            lines.append(
                f"| {_cell(check.metric)} | {_cell(check.entity)} | {_number(check.baseline)} | "
                f"{_number(check.current)} | {regression} | {check.limit_pct:g}% | {outcome} |"
            )
    lines.extend(_findings_lines("New findings", comparison.new_findings))
    lines.extend(_findings_lines("Escalated findings", comparison.escalated_findings))
    lines.extend(_findings_lines("Resolved findings", comparison.resolved_findings))
    if comparison.flaky_nodes:
        lines.extend(["", "### Flaky nodes", ""])
        for node in comparison.flaky_nodes:
            lines.append(f"- **{_cell(node.node)}**")
            if node.missing_runs:
                present = _cell(", ".join(node.present_runs))
                missing = _cell(", ".join(node.missing_runs))
                lines.append(f"  - Present in {present}. Missing in {missing}.")
            for rate in node.rates:
                measurements = _cell(
                    ", ".join(f"{run} {hz:g} Hz" for run, hz in rate.hz_by_run.items())
                )
                lines.append(
                    f"  - {_cell(rate.topic)} varied by {rate.spread_pct:.1f}% ({measurements})."
                )
            for run, findings in node.findings_by_run.items():
                description = (
                    _cell(", ".join(findings)) if findings else "no active findings"
                )
                lines.append(f"  - {_cell(run)} recorded {description}.")
    return "\n".join(lines) + "\n"
