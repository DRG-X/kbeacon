"""Exercise the Messages transport and judge the ranked, evidence-bound answers."""

import argparse
import json
import os
import sys
from pathlib import Path
from statistics import median
from time import perf_counter
from unittest.mock import patch

from evaluate import (
    EXPLAIN_LIMIT_MS,
    MAX_ACCURACY_DROP,
    MIN_DIAGNOSTIC_ACCURACY,
    REFERENCE_ACCURACY,
    judge,
    load_cases,
    load_observations,
)
from lens_server.anthropic import AnthropicConfig, AnthropicProvider, review_terminal
from lens_server.copilot import READ_LIMITS, Copilot, CopilotRequest, ProviderBudget
from lens_server.provider_budget import DailySpendLedger

MOCK_CONFIG = AnthropicConfig.model_validate(
    {
        "ask": {
            "model": "claude-mock-ask",
            "input_usd_per_million": 1,
            "output_usd_per_million": 1,
        },
        "explain": {
            "model": "claude-mock-explain",
            "input_usd_per_million": 1,
            "output_usd_per_million": 1,
        },
    }
)


def mocked_messages(request, timeout):
    """Select the ranked candidate through the same wire tool calls as the live model."""
    assert timeout > 0
    body = json.loads(request.data)
    messages = body["messages"]
    brief = json.loads(messages[0]["content"][0]["text"])
    candidates = brief["situation"]["candidates"]
    if candidates and len(messages) == 1:
        tool, arguments = "get_health", {}
    elif candidates and len(messages) == 3:
        tool, arguments = "kb_search", {"finding_ref": candidates[0]["ref"]}
    elif candidates and len(messages) == 5:
        tool = {"tf": "get_tf_tree", "qos": "get_qos_report"}.get(
            candidates[0]["category"], "get_topic_stats"
        )
        arguments = {"finding_ref": candidates[0]["ref"]}
    elif candidates and len(messages) == 7:
        tool, arguments = "get_evidence", {"finding_ref": candidates[0]["ref"]}
    elif len(messages) > 1:
        data = json.loads(messages[-1]["content"][0]["content"])
        tool = "submit_answer"
        arguments = {
            "selections": [
                {
                    "finding_ref": data["finding_ref"],
                    "evidence_refs": [item["ref"] for item in data["evidence"]],
                }
            ]
        }
    else:
        tool = "submit_answer"
        arguments = {"selections": []}
    return json.dumps(
        {
            "stop_reason": "tool_use",
            "content": [
                {
                    "type": "tool_use",
                    "id": f"toolu_eval_{len(messages)}",
                    "name": tool,
                    "input": arguments,
                }
            ],
            "usage": {"input_tokens": 16, "output_tokens": 10},
        }
    ).encode()


def evaluate(adapter, cases, *, cap: int, output: Path, live: bool) -> int:
    # The Copilot loop permits up to six Explain or eight Ask turns, including
    # one correction. Pay the most expensive configured route in the estimate.
    maximum_case_turns = max(READ_LIMITS[case.mode] + 2 for case in cases)
    turns = sum(READ_LIMITS[case.mode] + 2 for case in cases)
    estimate = adapter.maximum_turn_cost_microusd * turns
    if estimate > cap:
        raise ValueError(
            f"Run estimate is {estimate} micro-USD. Cap is {cap} micro-USD."
        )
    if live and (not sys.stdin.isatty() or not os.environ.get("ANTHROPIC_API_KEY")):
        raise ValueError(
            "Live evaluation needs a terminal for review and ANTHROPIC_API_KEY"
        )
    snapshots, findings = load_observations()
    case_audit = []
    assistant = Copilot(
        adapter,
        verify_unknowns=True,
        record_audit=case_audit.append,
        budget=ProviderBudget(
            session_calls=maximum_case_turns,
            daily_calls=turns,
            session_microusd=adapter.maximum_turn_cost_microusd * maximum_case_turns,
            daily_microusd=cap,
        ),
    )
    reports = []
    cost = 0
    audit_path = output / "audit.jsonl"
    output.mkdir(mode=0o700)
    with open(audit_path, "x", opener=_private_file) as audit:
        for case in cases:
            request = CopilotRequest(
                question=case.question,
                mode=case.mode,
                source=case.source,
                entities=list(case.selected_entities),
                local_only=False,
            )
            case_audit.clear()
            started = perf_counter()
            answer = assistant.answer(
                request,
                snapshots[case.scenario],
                findings[case.scenario],
                session_id=case.id,
            )
            elapsed_ms = (perf_counter() - started) * 1000
            for entry in case_audit:
                record = {
                    "case": case.id,
                    "request": json.loads(adapter.request_bytes(entry.payload)),
                    "status": entry.status,
                    "at": entry.at.isoformat(),
                    "usage": entry.usage.model_dump(),
                }
                audit.write(json.dumps(record) + "\n")
            audit.flush()
            cost += answer.usage.cost_microusd
            report = judge(
                case,
                answer,
                snapshots[case.scenario],
                findings[case.scenario],
                provider=request.source in (None, snapshots[case.scenario].source_id),
            )
            reports.append(
                report
                | {
                    "latency_ms": round(elapsed_ms, 3),
                    "mode": case.mode,
                    "fallback": answer.fallback_reason,
                    "provider_answered": answer.mode == "provider",
                    "tool_calls": len(answer.tool_trace),
                    "usage": answer.usage.model_dump(),
                }
            )
            if (
                answer.fallback_reason in {"budget", "review_denied"}
                or answer.usage.unmetered_provider_calls
                or cost > cap
            ):
                break

    answered = sum(
        report["actual"] == report["expected"] and not report["defects"]
        for report in reports
    )
    expected_evidence = sum(report["evidence_needed"] for report in reports)
    explain = [
        report["latency_ms"] for report in reports if report["mode"] == "explain"
    ]
    unanswerable = sum(report["expected"] is None for report in reports)
    diagnostic = [report for report in reports if report["expected"] is not None]
    diagnostic_accuracy = (
        sum(
            item["actual"] == item["expected"] and not item["defects"]
            for item in diagnostic
        )
        / len(diagnostic)
        if diagnostic
        else 0.0
    )
    result = {
        "transport": "anthropic_live" if live else "mock_messages",
        "cases": len(reports),
        "expected_cases": len(cases),
        "unanswerable": unanswerable,
        "provider_answers": sum(report["provider_answered"] for report in reports),
        "top_1_accuracy": answered / len(cases),
        "diagnostic_accuracy": diagnostic_accuracy,
        "hallucinated_entities": sum(
            len(report["unknown_entities"]) for report in reports
        ),
        "evidence_recall": (
            sum(report["evidence_matched"] for report in reports) / expected_evidence
            if expected_evidence
            else None
        ),
        "tool_calls": sum(report["tool_calls"] for report in reports),
        "unmetered_provider_calls": sum(
            report["usage"]["unmetered_provider_calls"] for report in reports
        ),
        "cache_creation_input_tokens": sum(
            report["usage"]["cache_creation_input_tokens"] for report in reports
        ),
        "cache_read_input_tokens": sum(
            report["usage"]["cache_read_input_tokens"] for report in reports
        ),
        "explain_median_ms": median(explain) if explain else None,
        "cost_microusd": cost if live else 0,
        "simulated_cost_microusd": None if live else cost,
        "maximum_estimate_microusd": estimate,
        "reports": reports,
    }
    gates = (
        len(reports) == len(cases),
        result["provider_answers"] >= 60,
        unanswerable > 0,
        result["top_1_accuracy"]
        >= max(MIN_DIAGNOSTIC_ACCURACY, REFERENCE_ACCURACY - MAX_ACCURACY_DROP),
        result["hallucinated_entities"] == 0,
        result["unmetered_provider_calls"] == 0,
        cost <= cap,
        diagnostic_accuracy
        >= max(MIN_DIAGNOSTIC_ACCURACY, REFERENCE_ACCURACY - MAX_ACCURACY_DROP),
        result["evidence_recall"] == 1.0,
        bool(explain) and median(explain) <= EXPLAIN_LIMIT_MS,
    )
    result["gates_passed"] = all(gates)
    with (output / "report.json").open("x") as stream:
        json.dump(result, stream, indent=2)
        stream.write("\n")
    print(
        json.dumps(
            {key: value for key, value in result.items() if key != "reports"}, indent=2
        )
    )
    return 0 if result["gates_passed"] else 1


def _private_file(path, flags):
    return os.open(path, flags, 0o600)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument(
        "--mock", action="store_true", help="run without network or a real key"
    )
    mode.add_argument(
        "--live-config", type=Path, help="opt in with model IDs and published prices"
    )
    parser.add_argument(
        "--cap-microusd", type=int, default=0, help="authorized whole-run spend"
    )
    parser.add_argument(
        "--output", type=Path, required=True, help="new private report directory"
    )
    args = parser.parse_args()
    cases = load_cases()
    try:
        if args.mock:
            adapter = AnthropicProvider(
                MOCK_CONFIG, review=lambda _: True, transport=mocked_messages
            )
            with patch.dict(os.environ, {"ANTHROPIC_API_KEY": "fixture-only"}):
                return evaluate(
                    adapter, cases, cap=10**9, output=args.output, live=False
                )
        config = AnthropicConfig.model_validate_json(args.live_config.read_bytes())
        ledger = (
            DailySpendLedger.for_user(config.daily_cap_microusd)
            if config.daily_cap_microusd is not None
            else None
        )
        adapter = AnthropicProvider(config, review=review_terminal, ledger=ledger)
        return evaluate(
            adapter, cases, cap=args.cap_microusd, output=args.output, live=True
        )
    except (ValueError, OSError) as error:
        parser.exit(2, f"{error}\n")
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
