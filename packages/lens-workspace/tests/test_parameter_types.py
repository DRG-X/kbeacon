import shutil
from pathlib import Path

import pytest
from lens_workspace import diagnose_workspace, scan_workspace

ROOT = Path(__file__).resolve().parents[3] / "fixtures/ws_param_types"
PACKAGE = "parameter_probe"
FAULT = f"{PACKAGE}/config/fault.yaml"
PROBE = f"{PACKAGE}/parameter_probe/probe.py"


def test_dep_011_anchors_the_conflicting_yaml_literal() -> None:
    report = diagnose_workspace(scan_workspace(ROOT))
    assert report.issues == ()
    [finding] = report.diagnostics
    assert (
        finding.code,
        finding.path,
        finding.line,
        finding.col,
        finding.severity,
    ) == (
        "DEP-011",
        FAULT,
        3,
        18,
        "warning",
    )
    assert "'pulse_count' for /lab/parameter_probe is a YAML double" in finding.detail
    assert f"{PROBE}:10 declares integer" in finding.detail
    assert finding.manifest_path == f"{PACKAGE}/package.xml"
    assert finding.repair == ()


def prepare(root: Path) -> Path:
    return shutil.copytree(ROOT / PACKAGE, root / PACKAGE)


@pytest.mark.parametrize(
    "value",
    ["4", '"4.0"', "true", "4e0", ".inf", "0x4", "[4.0]"],
)
def test_types_agree_or_require_other_ros_type_evidence(
    tmp_path: Path, value: str
) -> None:
    prepare(tmp_path)
    path = tmp_path / FAULT
    path.write_text(path.read_text().replace("4.0", value), encoding="utf-8")
    assert diagnose_workspace(scan_workspace(tmp_path)).diagnostics == ()


@pytest.mark.parametrize(
    "replace",
    [
        ("pulse_count: 4.0", "pulse_count: &pulse 4.0\n    unknown: *pulse"),
        ("pulse_count: 4.0", "pulse_count: !!float 4.0"),
        ("pulse_count: 4.0", "pulse_count: 4.0\n    pulse_count: 4"),
        ("/lab/parameter_probe:", "/**:"),
        ("/lab/parameter_probe:", "parameter_probe:"),
        ("/lab/parameter_probe:", "lab/parameter_probe:"),
        ("/lab/parameter_probe:", "/other/parameter_probe:"),
        ("period_s: 0.75", "period_s: " + "[" * 14 + "0" + "]" * 14),
        ("period_s: 0.75", "period_s: 0.75\n---\nroot: {}"),
        ("period_s: 0.75", f"period_s: {'0' * (64 * 1024)}"),
        ("period_s: 0.75", "period_s: [{nested: 4}]"),
    ],
)
def test_unsupported_yaml_cannot_supply_evidence(
    tmp_path: Path, replace: tuple[str, str]
) -> None:
    prepare(tmp_path)
    path = tmp_path / FAULT
    path.write_text(path.read_text().replace(*replace), encoding="utf-8")
    assert diagnose_workspace(scan_workspace(tmp_path)).diagnostics == ()


@pytest.mark.parametrize(
    "replace",
    [
        ('"pulse_count", -2', '"pulse_count", get_default()'),
        ('"pulse_count", -2', '"pulse_count", -2, descriptor=descriptor'),
        ('"pulse_count", -2', '"pulse_count", -2, ignore_override=True'),
        (
            '"pulse_count", -2',
            '"pulse_count", -2)\n        self.declare_parameter("pulse_count", 2.0',
        ),
        ('"pulse_count", -2', "key, -2"),
        (
            'self.declare_parameter("pulse_count", -2)',
            'if enabled:\n            self.declare_parameter("pulse_count", -2)',
        ),
        ('namespace="/lab"', "namespace=namespace"),
        ('namespace="/lab"', 'namespace="/lab", parameter_overrides=overrides'),
        (
            'super().__init__("parameter_probe", namespace="/lab")',
            'super().__init__("parameter_probe", namespace="/lab")\n        self = another_node',
        ),
        (
            "class ParameterProbe(RosNode):",
            "class ParameterProbe(RosNode):\n    declare_parameter = local_function",
        ),
        (
            "class ParameterProbe(RosNode):",
            "class ParameterProbe(RosNode):\n    def declare_parameters(self, *args):\n        pass\n",
        ),
        ("class ParameterProbe(RosNode):", "class ParameterProbe(ThirdPartyClass):"),
    ],
)
def test_unresolved_python_declarations_cannot_supply_evidence(
    tmp_path: Path, replace: tuple[str, str]
) -> None:
    prepare(tmp_path)
    path = tmp_path / PROBE
    assert replace[0] in path.read_text()
    path.write_text(path.read_text().replace(*replace), encoding="utf-8")
    assert diagnose_workspace(scan_workspace(tmp_path)).diagnostics == ()


def test_duplicate_code_nodes_are_ambiguous_even_when_one_has_unknown_types(
    tmp_path: Path,
) -> None:
    prepare(tmp_path)
    path = tmp_path / PROBE
    path.with_name("other.py").write_text(
        path.read_text().replace('"pulse_count", -2', '"pulse_count", get_default()'),
        encoding="utf-8",
    )
    assert diagnose_workspace(scan_workspace(tmp_path)).diagnostics == ()


def test_duplicate_packages_cannot_supply_evidence(tmp_path: Path) -> None:
    package = prepare(tmp_path)
    shutil.copytree(package, tmp_path / "second_package")
    scan = scan_workspace(tmp_path)
    assert any(issue.code == "duplicate_package" for issue in scan.issues)
    assert diagnose_workspace(scan).diagnostics == ()


def test_exact_root_node_scope_and_integer_override_for_double(tmp_path: Path) -> None:
    prepare(tmp_path)
    probe = tmp_path / PROBE
    probe.write_text(
        probe.read_text().replace('namespace="/lab"', 'namespace="/"'), encoding="utf-8"
    )
    path = tmp_path / FAULT
    path.write_text(
        "parameter_probe:\n  ros__parameters:\n    period_s: -2\n", encoding="utf-8"
    )
    [finding] = diagnose_workspace(scan_workspace(tmp_path)).diagnostics
    assert "'period_s' for /parameter_probe is a YAML integer" in finding.detail
    assert "declares double" in finding.detail
