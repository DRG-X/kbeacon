import shutil
from pathlib import Path

import pytest
from lens_workspace import diagnose_workspace, scan_workspace

ROOT = Path(__file__).resolve().parents[3] / "fixtures/ws_param_names"


def test_parameter_name_finding_anchors_the_literal_key() -> None:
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
        "DEP-010",
        "name_probe/config/fault.yaml",
        3,
        5,
        "warning",
    )
    assert "'pusle_count'" in finding.detail and "/lab/name_probe" in finding.detail
    assert finding.repair == ()


@pytest.mark.parametrize(
    "body",
    [
        'self.declare_parameter("pulse_count", get_default())',
        "declare_application_parameters(self)",
        'self.declare_parameter("pulse_count", 2)\n\n    def configure(self):\n        configure_parameters(self)',
        'self.declare_parameter("pulse_count", 2)\n        self.declare_parameters("", definitions)',
        'self.declare_parameter("pulse_count", 2)\n        self._parameters = definitions',
    ],
)
def test_open_parameter_sets_are_not_treated_as_complete(
    tmp_path: Path, body: str
) -> None:
    package = shutil.copytree(ROOT / "name_probe", tmp_path / "name_probe")
    source = package / "source.py"
    source.write_text(
        source.read_text().replace('self.declare_parameter("pulse_count", 2)', body),
        encoding="utf-8",
    )
    assert diagnose_workspace(scan_workspace(tmp_path)).diagnostics == ()
