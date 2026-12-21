"""Exercise incident report formats with generated rosbag data."""

import runpy
import shutil
import subprocess
import sys
from pathlib import Path

import pytest
from lens_bags import report_pdf
from lens_cli.main import main

GENERATOR = Path(__file__).resolve().parents[3] / "fixtures/bags/generate.py"


@pytest.fixture
def report_args(tmp_path: Path) -> list[str]:
    recordings = tmp_path / "recordings"
    runpy.run_path(str(GENERATOR))["generate"](recordings)
    return [
        "bag",
        "report",
        str(recordings / "sample.mcap"),
        "--cache",
        str(tmp_path / "cache"),
        "--expect-topic",
        "/expected_pose",
    ]


def test_report_formats_keep_text_on_stdout(report_args, tmp_path, capsys) -> None:
    assert main([*report_args]) == 0
    assert capsys.readouterr().out.startswith("<!doctype html>")
    assert main([*report_args, "--format", "markdown"]) == 0
    assert capsys.readouterr().out.startswith("# RosLens bag incident report")
    assert main([*report_args, "--format", "pdf"]) == 2
    assert "Specify --format pdf and --output together" in capsys.readouterr().err
    output = tmp_path / "report.pdf"
    assert main([*report_args, "--output", str(output)]) == 2
    assert not output.exists()


def test_pdf_unavailable_leaves_no_output(
    report_args, tmp_path, monkeypatch, capsys
) -> None:
    monkeypatch.setattr(report_pdf.shutil, "which", lambda _: None)
    output = tmp_path / "report.pdf"
    args = [*report_args, "--format", "pdf", "--output", str(output)]
    assert main(args) == 2
    expected = "Install system Chromium" if sys.platform == "linux" else "require Linux"
    assert expected in capsys.readouterr().err
    assert not output.exists()
    assert not list(tmp_path.glob(".roslens-report-*"))


def test_cli_prints_actual_report_in_isolated_chromium(
    report_args, tmp_path, capsys
) -> None:
    unshare = shutil.which("unshare")
    chromium = shutil.which("chromium") or shutil.which("chromium-browser")
    pdftotext = shutil.which("pdftotext")
    if sys.platform != "linux" or not (unshare and chromium and pdftotext):
        pytest.skip("Requires Linux Chromium, util-linux unshare and Poppler")
    probe = subprocess.run(
        [
            unshare,
            "--user",
            "--map-current-user",
            "--net",
            "--pid",
            "--fork",
            "--kill-child",
            "--mount-proc",
            "--",
            sys.executable,
            "-c",
            'import socket; assert socket.if_nameindex() == [(1, "lo")]',
        ],
        capture_output=True,
        check=False,
        timeout=5,
    )
    if probe.returncode:
        pytest.skip("Requires a namespace with only the isolated loopback interface")
    output_root = tmp_path / ("reports-in-a-nested-destination-" * 3)
    output_root.mkdir()
    output = output_root / "incident.pdf"
    args = [*report_args, "--format", "pdf", "--output", str(output)]
    assert main(args) == 0
    assert capsys.readouterr().out == ""
    content = output.read_bytes()
    assert content.startswith(b"%PDF-") and content.rstrip().endswith(b"%%EOF")
    text = subprocess.run(
        [pdftotext, str(output), "-"],
        capture_output=True,
        check=True,
        text=True,
        timeout=10,
    ).stdout
    assert "RosLens bag incident report" in text
    assert "BAG-008" in text and "/expected_pose" in text
    assert "/reading" in text and "Ruleset" in text
    assert main(args) == 2
    assert "destination already exists" in capsys.readouterr().err
    assert output.read_bytes() == content
    assert not list(output_root.glob(".roslens-report-*"))
