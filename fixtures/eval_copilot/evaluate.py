"""Gate the local Copilot on labelled observations and grounded evidence."""

import json
import re
from pathlib import Path
from statistics import median
from time import perf_counter

from cases import CASES, Case
from lens_core.models import Finding, Snapshot
from lens_core.rules import evaluate_snapshot
from lens_server.copilot import Copilot, CopilotAnswer, CopilotRequest
from scenarios import LOG_SIGNATURES, RULE_SETTINGS, load_scenarios

FIXTURES = Path(__file__).resolve().parents[1]
MIN_CASES = 100
MIN_DIAGNOSTIC_ACCURACY = 0.80
REFERENCE_ACCURACY = 1.0
MAX_ACCURACY_DROP = 0.03
EXPLAIN_LIMIT_MS = 12_000
ROS_NAME = re.compile(r"(?<![\w./])/[A-Za-z_][\w.-]*(?:/[A-Za-z_][\w.-]*)*")


def load_cases() -> tuple[Case, ...]:
    legacy = json.loads((FIXTURES / "eval_m1/cases.json").read_text(encoding="utf-8"))
    cases = (
        tuple(
            Case(
                **case,
                required_entities=(
                    "/fixture_qos",
                    "/fixture_qos_publisher",
                    "/fixture_qos_subscriber",
                )
                if case["expected"]
                else (),
            )
            for case in legacy
        )
        + CASES
    )
    if len(cases) < MIN_CASES:
        raise ValueError(f"The evaluation needs at least {MIN_CASES} cases")
    if len({case.id for case in cases}) != len(cases):
        raise ValueError("The evaluation contains duplicate case IDs")
    questions = {
        (case.scenario, " ".join(case.question.casefold().split())) for case in cases
    }
    if len(questions) != len(cases):
        raise ValueError(
            "The evaluation contains duplicate questions within a scenario"
        )
    return cases


def observed_entities(snapshot: Snapshot) -> set[str]:
    entities = {topic.name for topic in snapshot.topics}
    entities.update(log.node for log in snapshot.logs)
    for node in snapshot.nodes:
        entities.add(node.fqn)
        entities.update(endpoint.topic for endpoint in node.endpoints)
        entities.update(interface.name for interface in node.services + node.clients)
        entities.update(
            action.name for action in node.action_servers + node.action_clients
        )
    for frame in snapshot.tf.frames:
        entities.add(frame.id)
        entities.update(frame.conflicts)
        entities.update(frame.observed_topics)
        if frame.parent:
            entities.add(frame.parent)
    entities.update(
        sample.frame_id
        for topic in snapshot.topics
        if topic.stats
        for sample in topic.stats.header_samples
        if sample.frame_id
    )
    if snapshot.clock.clock_present is False:
        entities.add("/clock")  # An observed absence is evidence, too.
    return entities


def judge(
    case: Case,
    answer: CopilotAnswer,
    snapshot: Snapshot,
    findings: list[Finding],
    *,
    provider: bool = False,
) -> dict:
    known = {finding.id: finding for finding in findings}
    evidence = {
        (finding.id, item.id): item for finding in findings for item in finding.evidence
    }
    cited = {(item.finding_id, item.id) for item in answer.evidence}
    sections = answer.sections
    top = sections[0] if sections else None
    rendered = "\n".join(
        [
            answer.answer,
            *(section.title for section in sections),
            *(fix.title for fix in answer.suggested_fixes),
            *answer.unknowns,
        ]
    )
    entities = observed_entities(snapshot)
    names = {
        name if name in entities else name.rstrip(".")
        for name in ROS_NAME.findall(rendered)
    }
    names.update(name for section in sections for name in section.entities)
    unknown_names = sorted(names - entities)
    defects = []
    if not cited <= evidence.keys():
        defects.append("unknown_evidence")
    for section in sections:
        finding = known.get(section.finding_id)
        if (
            finding is None
            or section.rule_id != finding.rule_id
            or section.summary != finding.summary
            or section.title != finding.title
            or set(section.entities) != set(finding.entities)
            or not section.evidence_ids
            or not {(section.finding_id, key) for key in section.evidence_ids} <= cited
        ):
            defects.append("ungrounded_section")
            break
    if (
        "\n\n".join(section.summary for section in sections) != answer.answer
        and sections
    ):
        defects.append("ungrounded_answer_text")
    if not sections and (cited or answer.suggested_fixes or not answer.unknowns):
        defects.append("invalid_abstention")
    if any(
        fragment.casefold() in rendered.casefold() for fragment in case.forbidden_text
    ):
        defects.append("forbidden_claim")
    if provider and (answer.mode != "provider" or answer.fallback_reason):
        defects.append("provider_did_not_answer")
    elif not provider and (
        answer.mode != "local"
        or answer.tool_trace
        or answer.usage.provider_calls
        or answer.usage.cost_microusd
    ):
        defects.append("external_use")

    payloads = (
        [
            evidence[top.finding_id, key].payload
            for key in top.evidence_ids
            if (top.finding_id, key) in evidence
        ]
        if top
        else []
    )
    top_evidence = json.dumps(payloads, ensure_ascii=False)
    rows = [
        row
        for payload in payloads
        for row in (payload if isinstance(payload, list) else [payload])
        if isinstance(row, dict)
    ]
    observed = set(top.entities) if top else set()
    missing_entities = sorted(set(case.required_entities) - observed)
    missing_tokens = [
        token for token in case.evidence_tokens if token not in top_evidence
    ]
    missing_values = [
        (key, expected)
        for key, expected in case.evidence_values
        if not any(key in row and row[key] == expected for row in rows)
    ]
    evidence_needed = (
        len(case.required_entities)
        + len(case.evidence_tokens)
        + len(case.evidence_values)
    )
    return {
        "id": case.id,
        "expected": case.expected,
        "actual": top.rule_id if top else None,
        "evidence_needed": evidence_needed,
        "evidence_matched": (
            evidence_needed
            - len(missing_entities)
            - len(missing_tokens)
            - len(missing_values)
        ),
        "missing_evidence_entities": missing_entities,
        "missing_evidence_tokens": missing_tokens,
        "missing_evidence_values": missing_values,
        "unknown_entities": unknown_names,
        "defects": defects,
    }


def load_observations() -> tuple[dict[str, Snapshot], dict[str, list[Finding]]]:
    snapshots = load_scenarios()
    for name in ("qos_001", "healthy"):
        snapshots[name] = Snapshot.model_validate_json(
            (FIXTURES / "snapshots" / f"jazzy-fastrtps-{name}.json").read_bytes()
        )
    findings = {
        name: evaluate_snapshot(
            snapshot, settings=RULE_SETTINGS.get(name), log_signatures=LOG_SIGNATURES
        )
        for name, snapshot in snapshots.items()
    }
    return snapshots, findings


def main() -> int:
    cases = load_cases()
    snapshots, findings = load_observations()
    assistant = Copilot()
    reports = []
    explain_times = []
    tool_calls = provider_calls = cost_microusd = 0
    for case in cases:
        request = CopilotRequest(
            question=case.question,
            mode=case.mode,
            source=case.source,
            entities=list(case.selected_entities),
        )
        start = perf_counter()
        answer = assistant.answer(
            request, snapshots[case.scenario], findings[case.scenario]
        )
        elapsed_ms = (perf_counter() - start) * 1000
        if case.mode == "explain":
            explain_times.append(elapsed_ms)
        tool_calls += len(answer.tool_trace)
        provider_calls += answer.usage.provider_calls
        cost_microusd += answer.usage.cost_microusd
        reports.append(
            judge(case, answer, snapshots[case.scenario], findings[case.scenario])
        )
    misses = [report for report in reports if report["actual"] != report["expected"]]
    failures = [
        report
        for report in reports
        if report["defects"]
        or report["unknown_entities"]
        or report["evidence_needed"] != report["evidence_matched"]
    ]
    explain_median = median(explain_times)
    accuracy = 1 - len(misses) / len(reports)
    diagnostic_count = sum(case.expected is not None for case in cases)
    diagnostic_misses = sum(report["expected"] is not None for report in misses)
    diagnostic_accuracy = 1 - diagnostic_misses / diagnostic_count
    total_evidence = sum(report["evidence_needed"] for report in reports)
    evidence_recall = (
        sum(report["evidence_matched"] for report in reports) / total_evidence
    )
    result = {
        "mode": "deterministic_local",
        "cases": len(reports),
        "diagnostic_cases": diagnostic_count,
        "abstention_cases": len(cases) - diagnostic_count,
        "diagnostic_accuracy": round(diagnostic_accuracy, 4),
        "distinct_labelled_rules": len(
            {case.expected for case in cases if case.expected}
        ),
        "scenarios": len(snapshots),
        "correct": len(reports) - len(misses),
        "accuracy": round(accuracy, 4),
        "required_evidence_recall": round(evidence_recall, 4),
        "hallucinated_entity_count": sum(
            len(report["unknown_entities"]) for report in reports
        ),
        "explain_cases": len(explain_times),
        "median_explain_ms": round(explain_median, 3),
        "tool_calls": tool_calls,
        "provider_calls": provider_calls,
        "cost_microusd": cost_microusd,
        "top_one_misses": misses,
        "evidence_or_safety_failures": failures,
    }
    print(json.dumps(result, indent=2))
    regression_floor = REFERENCE_ACCURACY - MAX_ACCURACY_DROP
    return int(
        accuracy < regression_floor
        or diagnostic_accuracy < max(MIN_DIAGNOSTIC_ACCURACY, regression_floor)
        or bool(failures)
        or explain_median > EXPLAIN_LIMIT_MS
    )


if __name__ == "__main__":
    raise SystemExit(main())
