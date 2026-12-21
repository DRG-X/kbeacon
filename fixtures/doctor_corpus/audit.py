"""Run Doctor against labelled snapshots from public ROS stacks."""

import argparse
import json
import subprocess
from collections import Counter, defaultdict
from hashlib import sha256
from pathlib import Path


def signature(item: dict) -> tuple[str, tuple[str, ...]]:
    return item["rule_id"], tuple(sorted(item["entities"]))


def audit(manifest: Path) -> dict:
    cases = json.loads(manifest.read_text(encoding="utf-8"))
    seen: set[str] = set()
    by_rule: dict[str, Counter] = defaultdict(Counter)
    reports = []
    for case in cases:
        if case["id"] in seen:
            raise ValueError(f"Duplicate corpus case {case['id']}")
        seen.add(case["id"])
        path = manifest.parent / case["snapshot"]
        if digest := case.get("sha256"):
            if sha256(path.read_bytes()).hexdigest() != digest:
                raise ValueError(f"Capture checksum mismatch for {case['id']}: {path}")
        result = subprocess.run(
            ["lens", "doctor", "--snapshot", str(path), "--json", "--fail-on", "never"],
            check=True,
            capture_output=True,
            text=True,
            timeout=30,
        )
        labels = {}
        for label in case["labels"]:
            key = signature(label)
            if (
                key in labels
                or label["classification"]
                not in {
                    "confirmed",
                    "false_positive",
                    "benign",
                }
                or not label["reason"].strip()
            ):
                raise ValueError(f"Invalid label for {case['id']}: {key}")
            labels[key] = label
        rows = []
        observed = set()
        for finding in json.loads(result.stdout)["findings"]:
            key = signature(finding)
            observed.add(key)
            label = labels.get(key)
            classification = label["classification"] if label else "unreviewed"
            by_rule[key[0]][classification] += 1
            rows.append(
                {
                    "rule_id": key[0],
                    "entities": list(key[1]),
                    "classification": classification,
                    "reason": label["reason"] if label else None,
                    "summary": finding["summary"],
                }
            )
        missed = [
            label
            for key, label in labels.items()
            if label["classification"] == "confirmed" and key not in observed
        ]
        for label in missed:
            by_rule[label["rule_id"]]["missed"] += 1
        reports.append(
            {
                "id": case["id"],
                "upstream": case["upstream"],
                "capture_revision": case["capture_revision"],
                "public_stack": case["public_stack"],
                "findings": rows,
                "missed": missed,
            }
        )
    return {
        "public_stack_count": len(
            {case["upstream"] for case in reports if case["public_stack"]}
        ),
        "cases": reports,
        "by_rule": dict(sorted(by_rule.items())),
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("manifest", type=Path)
    parser.add_argument("--require-public-stacks", type=int, default=0)
    args = parser.parse_args()
    report = audit(args.manifest)
    print(json.dumps(report, indent=2))
    if args.require_public_stacks:
        if report["public_stack_count"] < args.require_public_stacks:
            parser.exit(1, "The audit has too few distinct public stacks.\n")
        if any(
            totals.get("unreviewed") or totals.get("missed")
            for totals in report["by_rule"].values()
        ):
            parser.exit(1, "The audit has unreviewed findings or missed controls.\n")


if __name__ == "__main__":
    main()
