import shutil
from pathlib import Path

import pytest
from lens_workspace import diagnose_workspace, scan_workspace

FIXTURE = Path(__file__).resolve().parents[3] / "fixtures/ws_param_batches"
PROBE = "batch_probe/source.py"


def test_parameter_batch_reports_exact_yaml_keys_and_values() -> None:
    report = diagnose_workspace(scan_workspace(FIXTURE))

    assert report.issues == ()
    assert [
        (item.code, item.path, item.line, item.col) for item in report.diagnostics
    ] == [
        ("DEP-010", "batch_probe/config/key_fault.yaml", 4, 7),
        ("DEP-011", "batch_probe/config/type_fault.yaml", 4, 20),
        ("DEP-011", "batch_probe/config/type_fault.yaml", 5, 15),
    ]
    key, namespaced_type, root_type = report.diagnostics
    assert "/lab/batch_probe" in key.detail and "'timing.pusle_count'" in key.detail
    assert f"{PROBE}:12 declares integer" in namespaced_type.detail
    assert f"{PROBE}:18 declares double" in root_type.detail


@pytest.mark.parametrize(
    ("before", "after"),
    [
        ('namespace="timing"', "namespace=prefix"),
        ('namespace="timing"', 'namespace="timing."'),
        ('("pulse_count", -2)', '("pulse_count", get_default())'),
        ('("pulse_count", -2)', '("pulse_count", -2, descriptor)'),
        ('("pulse_count", -2)', "(key, -2)"),
        ('("pulse_count", -2)', '*more_entries, ("pulse_count", -2)'),
        (
            '("mode", "automatic"),',
            '("mode", "automatic"),\n                *more_entries,',
        ),
        ("            ],\n", "            ],\n            ignore_override=True,\n"),
        ("        self.declare_parameters(", "        other.declare_parameters("),
    ],
)
def test_uncertain_batches_do_not_supply_parameter_evidence(
    tmp_path: Path, before: str, after: str
) -> None:
    shutil.copytree(FIXTURE / "batch_probe", tmp_path / "batch_probe")
    path = tmp_path / PROBE
    source = path.read_text(encoding="utf-8")
    assert before in source
    path.write_text(source.replace(before, after, 1), encoding="utf-8")

    report = diagnose_workspace(scan_workspace(tmp_path))
    assert report.issues == report.diagnostics == ()


def test_duplicate_batch_and_single_keys_do_not_supply_evidence(
    tmp_path: Path,
) -> None:
    shutil.copytree(FIXTURE / "batch_probe", tmp_path / "batch_probe")
    with (tmp_path / PROBE).open("a", encoding="utf-8") as writer:
        writer.write('        self.declare_parameter("timing.pulse_count", 0.5)\n')

    report = diagnose_workspace(scan_workspace(tmp_path))
    assert report.issues == ()
    [finding] = report.diagnostics
    assert "'warmup_s'" in finding.detail


@pytest.mark.parametrize("dotted_first", [True, False])
def test_duplicate_flattened_keys_do_not_supply_evidence(
    tmp_path: Path, dotted_first: bool
) -> None:
    shutil.copytree(FIXTURE / "batch_probe", tmp_path / "batch_probe")
    path = tmp_path / "batch_probe/config/type_fault.yaml"
    entries = ["    timing:\n      pulse_count: 4.0\n", "    timing.pulse_count: 4\n"]
    if dotted_first:
        entries.reverse()
    path.write_text("/lab/batch_probe:\n  ros__parameters:\n" + "".join(entries))

    report = diagnose_workspace(scan_workspace(tmp_path))
    assert report.issues == ()
    assert [item.code for item in report.diagnostics] == ["DEP-010"]
