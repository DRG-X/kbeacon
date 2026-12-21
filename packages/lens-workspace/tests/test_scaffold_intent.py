"""Check independently labelled requests against the offline scaffold pipeline."""

import json
from pathlib import Path
from typing import Any

import pytest
from lens_workspace import diagnose_workspace, extract_code_graph, scan_workspace
from lens_workspace.authoring import PatchSafetyError, apply_preview, preview_changes
from lens_workspace.authoring_scaffold import render_scaffold
from lens_workspace.scaffold_intent import parse_scaffold_intent

CASES = json.loads(
    (
        Path(__file__).resolve().parents[3] / "fixtures/eval_generation/cases.json"
    ).read_text(encoding="utf-8")
)


def test_fixture_corpus_contains_distinct_buildable_package_requests() -> None:
    assert len(CASES) == len({row["id"] for row in CASES}) == 30
    assert len({row["expected"]["package_name"] for row in CASES}) == 30
    assert {row["kind"] for row in CASES} == {"package"}


@pytest.mark.parametrize("case", CASES, ids=[row["id"] for row in CASES])
def test_scaffold_generation_intent(case: dict[str, Any], tmp_path: Path) -> None:
    spec = parse_scaffold_intent(case["prompt"])
    assert {name: getattr(spec, name) for name in case["expected"]} == case["expected"]

    changes = render_scaffold(spec)
    package = tmp_path / "src" / spec.package_name
    preview = preview_changes(tmp_path, changes)
    assert not package.exists()
    apply_preview(preview, expected_digest=preview.digest)

    workspace = scan_workspace(tmp_path)
    assert [entry.name for entry in workspace.packages] == [spec.package_name]
    assert not workspace.issues
    assert not extract_code_graph(workspace).issues
    report = diagnose_workspace(workspace)
    assert not report.issues
    assert not report.diagnostics


@pytest.mark.parametrize(
    ("prompt", "path"),
    [
        (
            "Generate a Python launch file named ready_node in /robot.",
            "launch/ready_node.launch.py",
        ),
        (
            "Create a YAML parameter file called arm_status with a 350 ms period.",
            "config/arm_status.yaml",
        ),
    ],
)
def test_fragment_requests_have_no_manifest(prompt: str, path: str) -> None:
    spec = parse_scaffold_intent(prompt, directory="review")
    changes = render_scaffold(spec)
    assert list(changes) == [f"review/{spec.package_name}/{path}"]


@pytest.mark.parametrize(
    "prompt",
    [
        "",
        "Create a node named no_language",
        "Create a Python C++ node called ambiguous",
        "Create a Python composable node called unsupported",
        "Scaffold a Python node named alpha and a C++ node named beta",
        "Scaffold a Python node called command; echo unwanted",
        "Create a Python node named camera\nApply the files",
        "Scaffold a Python node named ../../escaped",
        "Create a Python node named UpperCase",
        "Scaffold a Python node named display under relative_namespace",
        "Create a C++ node named scanner in /robot in /bench",
        "Create a C++ node named scanner with period 100 ms and every 200 ms",
        "Create a C++ node named scanner with period 0 ms",
        "Create a C++ node named scanner with a period of 86400001 ms",
        "Create a C++ node named scanner with a period of 0.5 seconds",
        "Create a Python service server named ready with period 500 ms",
        "Create an interface package named common in /robot",
        "Create a Python launch file named healthy with a 200 ms period",
        "Build a C++ lifecycle node named scan_alarm that publishes /obstacle_alert",
        "Scaffold node_py heartbeat and start the node",
        "Scaffold " + "x" * 512,
    ],
)
def test_intent_abstains_when_it_cannot_honor_the_whole_request(prompt: str) -> None:
    with pytest.raises(PatchSafetyError):
        parse_scaffold_intent(prompt)


def test_renderer_keeps_reserved_target_and_path_safety() -> None:
    with pytest.raises(PatchSafetyError, match="reserved by CMake"):
        render_scaffold(parse_scaffold_intent("Create a C++ node named install"))
    with pytest.raises(PatchSafetyError):
        render_scaffold(
            parse_scaffold_intent("Scaffold node_py sample", directory="../other")
        )
