import shutil
from pathlib import Path

import pytest
from lens_workspace import diagnose_workspace, scan_workspace

FIXTURE = Path(__file__).resolve().parents[3] / "fixtures/ws_param_explicit"


def test_parameter_type_members_supply_numeric_types_and_closed_names():
    report = diagnose_workspace(scan_workspace(FIXTURE))
    assert report.issues == ()
    assert [
        (item.code, Path(item.path).name, item.line, item.col)
        for item in report.diagnostics
    ] == [
        ("DEP-011", "double_fault.yaml", 4, 11),
        ("DEP-011", "integer_fault.yaml", 3, 12),
        ("DEP-010", "key_fault.yaml", 3, 5),
    ]
    double, integer, key = report.diagnostics
    assert "source.py:11 declares double" in double.detail
    assert "source.py:10 declares integer" in integer.detail
    assert "'tics'" in key.detail


@pytest.mark.parametrize(
    "binding",
    [
        "from rclpy.parameter import Parameter as Param",
        "import rclpy.parameter as rp",
        "from rclpy import parameter as rp",
        "import rclpy.parameter",
    ],
)
def test_parameter_import_paths(tmp_path, binding):
    package = shutil.copytree(FIXTURE / "typed_probe", tmp_path / "typed_probe")
    path = package / "source.py"
    source = path.read_text().replace(
        "from rclpy.parameter import Parameter as Param", binding
    )
    if "as Param" not in binding:
        prefix = "rp" if "as rp" in binding else "rclpy.parameter"
        source = source.replace("Param.Type", prefix + ".Parameter.Type")
    path.write_text(source)
    report = diagnose_workspace(scan_workspace(tmp_path))
    assert sorted(item.code for item in report.diagnostics) == [
        "DEP-010",
        "DEP-011",
        "DEP-011",
    ]


@pytest.mark.parametrize(
    "binding",
    [
        "from other.parameter import Parameter as Param",
        "from rclpy.parameter import Parameter as Param\nParam = something",
        "from rclpy.parameter import Parameter as Param\nParam.Type = something",
        "from rclpy.parameter import Parameter as Param\nParam.Type.INTEGER = 1.0",
        "from rclpy.parameter import Parameter as Param\ndel Param.Type.DOUBLE",
    ],
)
def test_unresolved_parameter_enum_is_not_evidence(tmp_path, binding):
    package = shutil.copytree(FIXTURE / "typed_probe", tmp_path / "typed_probe")
    path = package / "source.py"
    path.write_text(
        path.read_text().replace(
            "from rclpy.parameter import Parameter as Param", binding
        )
    )
    assert diagnose_workspace(scan_workspace(tmp_path)).diagnostics == ()
