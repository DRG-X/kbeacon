"""Render shareable incident reports from recorded evidence."""

from __future__ import annotations

from collections.abc import Sequence
from html import escape
from importlib.metadata import PackageNotFoundError, version
from pathlib import Path
from typing import TYPE_CHECKING, Literal

from lens_core.branding import PRODUCT_NAME
from lens_core.models import Finding

from lens_bags.detectors import RULESET_VERSION

if TYPE_CHECKING:
    from lens_bags.index import BagLogError, BagSummary

ReportFormat = Literal["html", "markdown"]
_TRUNCATED_LOGS = "More recorded log errors are available in the local timeline."


def _range(finding: Finding) -> tuple[int, int]:
    payload = finding.evidence[0].payload
    assert isinstance(payload, dict)
    start, end = payload["start_ns"], payload["end_ns"]
    assert isinstance(start, int) and isinstance(end, int)
    return start, end


def _clock(timestamp_ns: int, start_ns: int) -> str:
    return f"+{(timestamp_ns - start_ns) / 1_000_000_000:.3f} s"


def _time_label(finding: Finding, start_ns: int) -> str:
    first, last = _range(finding)
    start = _clock(first, start_ns)
    return start if last == first else f"{start} to {_clock(last, start_ns)}"


def _log_label(error: BagLogError, start_ns: int) -> str:
    timestamp = error.timestamp_ns
    return f"{_clock(timestamp, start_ns)} · {error.level.upper()} on /rosout · {timestamp} ns"


def _events(
    start_ns: int, findings: list[Finding], log_errors: Sequence[BagLogError]
) -> list[str]:
    rows = [
        (_range(item)[0], f"{_time_label(item, start_ns)} · {item.rule_id}")
        for item in findings
    ]
    rows.extend(
        (error.timestamp_ns, _log_label(error, start_ns)) for error in log_errors
    )
    return [label for _, label in sorted(rows, key=lambda row: row[0])]


def _tool_version() -> str:
    try:
        return version("lens-bags")
    except PackageNotFoundError:
        return "development checkout"


def _markdown_text(value: str) -> str:
    text = escape(value.replace("\n", " "), quote=False).replace("\\", "\\\\")
    for character in "|[]*_`":
        text = text.replace(character, "\\" + character)
    return text


def _markdown(
    summary: BagSummary,
    findings: list[Finding],
    log_errors: Sequence[BagLogError],
    more_log_errors: bool,
) -> str:
    start_ns = summary.bag.start_ns
    rows = [
        f"# {_markdown_text(PRODUCT_NAME)} bag incident report",
        "",
        "## Environment",
        "",
        f"- Recording `{_markdown_text(Path(summary.bag.path).name)}`",
        f"- Storage `{summary.storage}`",
        f"- ROS distribution `{_markdown_text(summary.ros_distro or 'unknown')}`",
        f"- Duration {summary.bag.duration_s:.3f} s",
        f"- Tool {_tool_version()} · Ruleset {RULESET_VERSION}",
        "",
        "## Timeline of events",
        "",
    ]
    events = _events(start_ns, findings, log_errors)
    rows.extend(f"- {_markdown_text(label)}" for label in events)
    if not events:
        rows.append("No findings or recorded log errors.")
    if more_log_errors:
        rows.extend(("", _TRUNCATED_LOGS))
    rows.extend(("", "## Findings", ""))
    for item in findings:
        rows.extend(
            (
                f"### {item.rule_id} · {_markdown_text(item.title)}",
                "",
                _markdown_text(item.summary),
                "",
            )
        )
    rows.extend(("## Suggested actions", ""))
    rows.extend(
        f"- {item.rule_id} · {_markdown_text(fix.title)}"
        for item in findings
        for fix in item.fixes
    )
    rows.extend(
        (
            "",
            "## Appendix",
            "",
            "| Topic | Type | Messages | Gaps |",
            "| --- | --- | ---: | ---: |",
        )
    )
    rows.extend(
        f"| {_markdown_text(topic.name)} | {_markdown_text(topic.type)} | {topic.count} | {topic.gap_count} |"
        for topic in summary.topics
    )
    return "\n".join(rows) + "\n"


def _timeline(
    summary: BagSummary, findings: list[Finding], log_errors: Sequence[BagLogError]
) -> str:
    start, stop = summary.bag.start_ns, summary.bag.end_ns
    duration = max(1, stop - start)
    track = 880
    marks = []
    for row, item in enumerate(findings):
        first, last = _range(item)
        x = 20 + (first - start) * track / duration
        width = max((last - first) * track / duration, 3)
        color = "#b91c1c" if item.severity == "error" else "#a24c00"
        y = 12 + (row % 5) * 5
        marks.append(
            f'<rect x="{x:.3f}" y="{y}" width="{width:.3f}" height="4" fill="{color}">'
            f"<title>{escape(item.rule_id)} · {escape(_time_label(item, start))}</title></rect>"
        )
    for error in log_errors:
        x = 20 + (error.timestamp_ns - start) * track / duration
        marks.append(
            f'<circle cx="{x:.3f}" cy="42" r="3.5" fill="#b91c1c">'
            f"<title>{escape(_log_label(error, start))}</title></circle>"
        )
    return (
        '<svg viewBox="0 0 920 66" role="img" aria-label="Timeline of recorded findings and log errors">'
        '<line x1="20" y1="42" x2="900" y2="42" stroke="#596a7a" />'
        + "".join(marks)
        + '<text x="20" y="61" font-size="14" fill="#263d50">0 s</text>'
        + f'<text x="900" y="61" text-anchor="end" font-size="14" fill="#263d50">{summary.bag.duration_s:.3f} s</text></svg>'
    )


def _html(
    summary: BagSummary,
    findings: list[Finding],
    log_errors: Sequence[BagLogError],
    more_log_errors: bool,
) -> str:
    start = summary.bag.start_ns
    events = "".join(
        f"<li>{escape(label)}</li>" for label in _events(start, findings, log_errors)
    )
    table_rows = "".join(
        f"<tr><th scope='row'>{escape(topic.name)}</th><td>{escape(topic.type)}</td>"
        f"<td>{topic.count}</td><td>{topic.gap_count}</td></tr>"
        for topic in summary.topics
    )
    finding_cards = "".join(
        f"<li><h3>{escape(item.rule_id)} · {escape(item.title)}</h3>"
        f"<p>{escape(item.summary)}</p></li>"
        for item in findings
    )
    actions = "".join(
        f"<li>{escape(item.rule_id)} · {escape(fix.title)}</li>"
        for item in findings
        for fix in item.fixes
    )
    return f"""<!doctype html>
<html lang="en">
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'">
<title>{escape(PRODUCT_NAME)} bag incident report</title>
<style>
  body{{margin:0;background:#f5f8fa;color:#10283a;font:16px/1.55 system-ui,sans-serif}}
  main{{max-width:58rem;margin:auto;padding:2rem 1rem 4rem}}
  h1,h2,h3{{line-height:1.2}} section{{margin-block:2rem}}
  dl{{display:grid;grid-template-columns:max-content 1fr;gap:.25rem 1rem}}
  dt{{font-weight:700}} dd{{margin:0;overflow-wrap:anywhere}}
  table{{width:100%;border-collapse:collapse}} th,td{{padding:.45rem;text-align:left;border-bottom:1px solid #b8c7d2;overflow-wrap:anywhere}}
  svg{{display:block;width:100%;height:auto}} footer{{font-size:.875rem;color:#394e60}}
</style>
<main>
  <h1>{escape(PRODUCT_NAME)} bag incident report</h1>
  <section><h2>Environment</h2><dl>
    <dt>Recording</dt><dd>{escape(Path(summary.bag.path).name)}</dd>
    <dt>Storage</dt><dd>{summary.storage}</dd>
    <dt>ROS distribution</dt><dd>{escape(summary.ros_distro or "unknown")}</dd>
    <dt>Duration</dt><dd>{summary.bag.duration_s:.3f} s</dd>
  </dl></section>
  <section><h2>Timeline of events</h2>{_timeline(summary, findings, log_errors)}
    {f"<ul>{events}</ul>" if events else "<p>No findings or recorded log errors.</p>"}
    {f"<p>{_TRUNCATED_LOGS}</p>" if more_log_errors else ""}</section>
  <section><h2>Findings</h2><ul>{finding_cards}</ul></section>
  <section><h2>Suggested actions</h2><ul>{actions}</ul></section>
  <section><h2>Appendix</h2><table><caption>Recorded topics</caption><thead>
    <tr><th scope="col">Topic</th><th scope="col">Type</th><th scope="col">Messages</th><th scope="col">Gaps</th></tr>
    </thead><tbody>{table_rows}</tbody></table></section>
  <footer>Tool {escape(_tool_version())} · Ruleset {RULESET_VERSION}</footer>
</main>
</html>
"""


def render_report(
    summary: BagSummary,
    findings: list[Finding],
    format: ReportFormat,
    *,
    log_errors: Sequence[BagLogError] = (),
    more_log_errors: bool = False,
) -> str:
    if format == "html":
        return _html(summary, findings, log_errors, more_log_errors)
    if format == "markdown":
        return _markdown(summary, findings, log_errors, more_log_errors)
    raise ValueError(f"Unsupported incident report format: {format}")
