"""Evaluate local answers on recorded healthy and endpoint-mismatch fixtures."""

import json
from pathlib import Path
from statistics import median
from time import perf_counter

from lens_core.models import Snapshot
from lens_core.rules import evaluate_snapshot
from lens_server.copilot import Copilot, CopilotRequest

ROOT = Path(__file__).resolve().parent


def main() -> int:
    cases = json.loads((ROOT / "cases.json").read_text(encoding="utf-8"))
    snapshots = {
        name: Snapshot.model_validate_json(
            (ROOT.parent / "snapshots" / f"jazzy-fastrtps-{name}.json").read_bytes()
        )
        for name in ("qos_001", "healthy")
    }
    assistant = Copilot()
    findings = {
        name: evaluate_snapshot(snapshot) for name, snapshot in snapshots.items()
    }
    times = []
    failures = []
    for case in cases:
        name = case["scenario"]
        start = perf_counter()
        answer = assistant.answer(
            CopilotRequest(question=case["question"]), snapshots[name], findings[name]
        )
        times.append((perf_counter() - start) * 1000)
        actual = answer.sections[0].rule_id if answer.sections else None
        known = {evidence.id for item in findings[name] for evidence in item.evidence}
        if (
            actual != case["expected"]
            or not {item.id for item in answer.evidence} <= known
            or answer.usage.provider_calls
            or answer.usage.cost_microusd
        ):
            failures.append(case["id"])
    print(
        json.dumps(
            {
                "mode": "deterministic",
                "cases": len(cases),
                "passed": len(cases) - len(failures),
                "median_ms": round(median(times), 3),
                "failures": failures,
            },
            indent=2,
        )
    )
    return int(bool(failures))


if __name__ == "__main__":
    raise SystemExit(main())
