"""Prepare independent, locally interpreted scaffold packages for compilation."""

import json
import sys
from dataclasses import asdict
from pathlib import Path

from lens_workspace import diagnose_workspace, extract_code_graph, scan_workspace
from lens_workspace.authoring import apply_preview, preview_changes
from lens_workspace.authoring_scaffold import render_scaffold
from lens_workspace.scaffold_intent import parse_scaffold_intent


def prepare(stage: Path) -> None:
    cases = json.loads(
        Path(__file__).with_name("cases.json").read_text(encoding="utf-8")
    )
    if len(cases) != 30 or len({case["id"] for case in cases}) != 30:
        raise ValueError("Expected 30 distinct generation cases")
    packages: list[str] = []
    for case in cases:
        spec = parse_scaffold_intent(case["prompt"])
        observed = asdict(spec)
        if case["kind"] != "package" or any(
            observed[key] != value for key, value in case["expected"].items()
        ):
            raise ValueError(f"Incorrect scaffold intent for case {case['id']}")
        rendered = render_scaffold(spec)
        expected_manifest = f"src/{spec.package_name}/package.xml"
        if spec.package_name in packages or expected_manifest not in rendered:
            raise ValueError(f"Invalid standalone package for case {case['id']}")
        packages.append(spec.package_name)
        preview = preview_changes(stage, rendered)
        apply_preview(preview, expected_digest=preview.digest)
    scan = scan_workspace(stage)
    diagnostics = diagnose_workspace(scan)
    if scan.issues or diagnostics.issues or diagnostics.diagnostics:
        raise ValueError(
            f"Generated workspace diagnostics: {scan.issues} {diagnostics}"
        )
    graph = extract_code_graph(scan)
    if graph.issues:
        raise ValueError(f"Generated source parsing failed: {graph.issues}")
    (stage / "packages.txt").write_text("\n".join(packages) + "\n", encoding="utf-8")


def score(stage: Path, report: Path) -> int:
    requested = (stage / "packages.txt").read_text(encoding="utf-8").splitlines()
    rows = [
        line.split("\t") for line in report.read_text(encoding="utf-8").splitlines()
    ]
    if (
        len(rows) != len(requested)
        or [row[0] for row in rows] != requested
        or any(len(row) != 2 or row[1] not in {"pass", "fail"} for row in rows)
    ):
        raise ValueError("The build runner did not report every requested package")
    failed = [package for package, state in rows if state == "fail"]
    passed = len(requested) - len(failed)
    print(
        json.dumps(
            {"cases": len(rows), "passed": passed, "failed_packages": failed}, indent=2
        )
    )
    return int(passed * 100 < len(rows) * 90)


if __name__ == "__main__":
    stage = Path(sys.argv[1])
    if len(sys.argv) == 2:
        prepare(stage)
    else:
        raise SystemExit(score(stage, Path(sys.argv[2])))
