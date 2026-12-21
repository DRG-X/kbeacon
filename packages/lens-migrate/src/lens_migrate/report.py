"""Render a reference-backed migration plan for local review."""

from html import escape
from typing import TYPE_CHECKING

from lens_migrate.planner import Finding, MigrationPlan

if TYPE_CHECKING:
    from lens_workspace.build_log import BuildLogReport


def _inline(text: str) -> str:
    return escape(text).replace("`", "&#96;").replace("\n", " ").replace("\r", " ")


def render_report(
    plan: MigrationPlan,
    *,
    build: "BuildLogReport | None" = None,
    priority: tuple[Finding, ...] = (),
) -> str:
    lines = [
        f"# ROS 2 migration preview · {plan.from_distro} to {plan.to_distro}",
        "",
        "Target build verification is pending.",
    ]
    if priority:
        lines.extend(("", "## Provider-selected review priority", ""))
        for item in priority:
            location = _inline(f"{item.path}:{item.line}:{item.column}")
            lines.append(
                f"- **{item.rule_id}** `{location}` · {_inline(item.recommendation)} [Release evidence]({item.source_url})"
            )
    for disposition, title in (
        ("auto_fixable", "Auto-fixable preview"),
        ("needs_review", "Needs review"),
        ("manual", "Manual changes"),
    ):
        findings = [
            finding for finding in plan.findings if finding.disposition == disposition
        ]
        lines.extend(("", f"## {title}", ""))
        if not findings:
            lines.append("No catalogue matches in the inspected source.")
        for item in findings:
            location = _inline(f"{item.path}:{item.line}:{item.column}")
            lines.append(
                f"- **{item.rule_id}** `{location}` · {_inline(item.recommendation)} [Release evidence]({item.source_url})"
            )
    if plan.issues:
        lines.extend(("", "## Scan issues", ""))
        lines.extend(
            f"- `{_inline(issue.path)}` · {_inline(issue.detail)}"
            for issue in plan.issues
        )
    if build is not None:
        lines.extend(("", "## Supplied colcon build evidence", ""))
        if build.truncated:
            lines.append("The parser stopped at its log limit.")
        if build.summary is None:
            lines.append("The log has no observed completion summary.")
        else:
            summary = build.summary
            lines.append(f"Observed finished packages · {summary.finished}.")
            for label, names in (
                ("Failed", summary.failed),
                ("Aborted", summary.aborted),
                ("Reported test failures", summary.test_failures),
            ):
                if names:
                    lines.append(f"{label} · {', '.join(names)}.")
            if summary.not_processed is not None:
                lines.append(f"Packages not processed · {summary.not_processed}.")
        for package in build.packages:
            exit_code = (
                f", exit {package.exit_code}" if package.exit_code is not None else ""
            )
            lines.append(
                f"- `{package.name}` · {package.state}{exit_code} · log line {package.log_line}"
            )
        for issue in build.diagnostics:
            location = None
            if issue.source:
                location = f"{issue.source.path}:{issue.source.line}"
                if issue.source.column is not None:
                    location += f":{issue.source.column}"
            label = (
                f"`{_inline(location)}`" if location else f"log line {issue.log_line}"
            )
            lines.append(
                f"- {issue.severity.upper()} · {label} · {_inline(issue.message)}"
            )
    return "\n".join(lines) + "\n"
