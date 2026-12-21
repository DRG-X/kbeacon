"""Machine and human-readable output for an offline or live diagnosis."""

import json
from collections.abc import Iterable, Sequence
from html import escape
from urllib.parse import quote

from lens_core.diagnostics import WEIGHTS, HealthReport
from lens_core.models import Finding, Snapshot


def graph_document(snapshot: Snapshot, format: str) -> str:
    if format == "json":
        return snapshot.model_dump_json(indent=2)
    topics = sorted(
        {topic.name for topic in snapshot.topics}
        | {endpoint.topic for node in snapshot.nodes for endpoint in node.endpoints}
    )
    topic_ids = {topic: f"topic{index}" for index, topic in enumerate(topics)}
    lines = ["digraph roslens {" if format == "dot" else "flowchart LR"]
    vertices = [(f"node{index}", node.fqn) for index, node in enumerate(snapshot.nodes)]
    vertices.extend((topic_ids[topic], topic) for topic in topics)
    for vertex, label in vertices:
        if format == "dot":
            lines.append(f"  {vertex} [label={json.dumps(label)}];")
        else:
            encoded = (
                label.replace("&", "#38;")
                .replace('"', "#quot;")
                .replace("<", "#60;")
                .replace(">", "#62;")
            )
            lines.append(f'  {vertex}["{encoded}"]')
    for index, node in enumerate(snapshot.nodes):
        for endpoint in node.endpoints:
            topic_id = topic_ids[endpoint.topic]
            start, end = (
                (f"node{index}", topic_id)
                if endpoint.kind == "pub"
                else (topic_id, f"node{index}")
            )
            lines.append(
                f"  {start} -> {end};" if format == "dot" else f"  {start} --> {end}"
            )
    if format == "dot":
        lines.append("}")
    return "\n".join(lines)


def diagnosis(report: HealthReport, format: str) -> str:
    if format == "json":
        return report.model_dump_json(indent=2)
    heading = f"RosLens health {report.score}/100 · {report.source_id}"
    budget = report.observer_budget
    limits = (
        f"Default live observer budget · {budget.max_cpu_percent:g}% of one CPU core · "
        f"{budget.max_memory_bytes / 1_000_000:g} MB RSS · "
        f"{budget.max_bandwidth_bytes_s / 1_000_000:g} MB/s received data"
    )
    return finding_document(
        report.findings, heading, format, details=() if format == "sarif" else (limits,)
    )


def finding_document(
    findings: Sequence[Finding],
    heading: str,
    format: str,
    *,
    details: Sequence[str] = (),
) -> str:
    if format == "sarif":
        return json.dumps(
            {
                "$schema": "https://json.schemastore.org/sarif-2.1.0.json",
                "version": "2.1.0",
                "runs": [
                    {
                        "tool": {"driver": {"name": "RosLens"}},
                        **(
                            {"properties": {"scanNotes": list(details)}}
                            if details
                            else {}
                        ),
                        "results": [
                            {
                                "ruleId": finding.rule_id,
                                "level": {
                                    "critical": "error",
                                    "error": "error",
                                    "warning": "warning",
                                    "info": "note",
                                }[finding.severity],
                                "message": {"text": finding.summary},
                                "properties": {
                                    "entities": finding.entities,
                                    "status": finding.status,
                                    "evidence": [
                                        item.model_dump(mode="json")
                                        for item in finding.evidence
                                    ],
                                },
                                **(
                                    {
                                        "locations": [
                                            {
                                                "physicalLocation": {
                                                    "artifactLocation": {
                                                        "uri": quote(ref.file, safe="/")
                                                    },
                                                    "region": {
                                                        "startLine": ref.line,
                                                        "startColumn": ref.col,
                                                    },
                                                }
                                            }
                                            for ref in finding.code_refs
                                        ]
                                    }
                                    if finding.code_refs
                                    else {}
                                ),
                                **(
                                    {
                                        "suppressions": [
                                            {"kind": "external", "status": "accepted"}
                                        ]
                                    }
                                    if finding.status == "muted"
                                    else {}
                                ),
                            }
                            for finding in findings
                        ],
                    }
                ],
            },
            indent=2,
        )
    if format == "html":
        entries = "".join(
            f"<li><strong>{escape(item.severity.upper() + ' ' + item.rule_id)}</strong> "
            f"{'(Muted) ' if item.status == 'muted' else ''}{escape(item.summary)}</li>"
            for item in findings
        )
        paragraphs = "".join(f"<p>{escape(detail)}</p>" for detail in details)
        return f"<!doctype html><html lang=en><meta charset=utf-8><title>RosLens diagnosis</title><h1>{escape(heading)}</h1>{paragraphs}<ul>{entries}</ul></html>"
    lines = (
        [f"# {heading}", "", *details, ""] if format == "md" else [heading, *details]
    )
    for item in findings:
        state = "(Muted) " if item.status == "muted" else ""
        line = f"[{item.severity.upper()}] {item.rule_id} {state}{item.summary}"
        lines.append(f"- {line}" if format == "md" else line)
    return "\n".join(lines)


def exceeds(report: HealthReport, threshold: str) -> bool:
    return findings_exceed(report.findings, threshold)


def findings_exceed(findings: Iterable[Finding], threshold: str) -> bool:
    return threshold != "never" and any(
        item.status in {"open", "ack"} and WEIGHTS[item.severity] >= WEIGHTS[threshold]
        for item in findings
    )
