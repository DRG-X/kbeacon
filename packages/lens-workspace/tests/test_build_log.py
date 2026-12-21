from pathlib import Path

import pytest
from lens_workspace import scan_workspace
from lens_workspace.build_log import read_colcon_log

ROOT = Path(__file__).resolve().parents[3] / "fixtures/ws_build_log"
CPP = ROOT / "src/build_probe/src/main.cpp"


def test_colcon_summary_status_and_confined_diagnostics(tmp_path: Path) -> None:
    log = tmp_path / "console.log"
    log.write_text(
        f"Starting >>> build_probe\nStarting >>> second\n"
        f"--- stderr: build_probe\n"
        f"\x1b[1m{CPP}:4:10: error: missing symbol\x1b[0m\n"
        f"/opt/ros/jazzy/header.hpp:9: warning: dependency warning\n"
        f"CMake Error at CMakeLists.txt:5 (message):\n"
        f"  Fixture could not configure build_probe\n"
        f"---\nFailed   <<< build_probe [0.20s, exited with code 2]\n"
        f"Aborted  <<< second [0.22s]\n"
        f"\nSummary: 0 packages finished [0.28s]\n"
        f"  1 package failed: build_probe\n  1 package aborted: second\n"
        f"  1 package had stderr output: build_probe\n  3 packages not processed\n",
        encoding="utf-8",
    )
    report = read_colcon_log(scan_workspace(ROOT), log)
    assert [(item.name, item.state, item.exit_code) for item in report.packages] == [
        ("build_probe", "failed", 2),
        ("second", "aborted", None),
    ]
    assert report.summary is not None
    assert report.summary.finished == 0
    assert report.summary.failed == ("build_probe",)
    assert report.summary.aborted == ("second",)
    assert report.summary.stderr == ("build_probe",)
    assert report.summary.test_failures is None
    assert report.summary.not_processed == 3
    compiler, external, cmake = report.diagnostics
    assert (compiler.tool, compiler.severity, compiler.package, compiler.message) == (
        "compiler",
        "error",
        "build_probe",
        "missing symbol",
    )
    assert compiler.log_line == 4
    assert compiler.source is not None
    assert (compiler.source.path, compiler.source.line, compiler.source.column) == (
        "src/build_probe/src/main.cpp",
        4,
        10,
    )
    assert external.severity == "warning"
    assert external.source is None
    assert cmake.tool == "cmake" and cmake.log_line == 6
    assert cmake.message == "Fixture could not configure build_probe"
    assert cmake.source is not None
    assert (cmake.source.path, cmake.source.line, cmake.source.column) == (
        "src/build_probe/CMakeLists.txt",
        5,
        None,
    )


def test_partial_and_healthy_colcon_logs(tmp_path: Path) -> None:
    log = tmp_path / "console.log"
    log.write_text("Starting >>> build_probe\n")
    partial = read_colcon_log(scan_workspace(ROOT), log)
    assert partial.summary is None
    assert (
        partial.packages[0].state == "started" and partial.packages[0].exit_code is None
    )
    assert partial.diagnostics == ()

    log.write_text(
        "Starting >>> build_probe\r\nFinished <<< build_probe [0.44s]\r\n\r\n"
        "Summary: 1 package finished [0.51s]\r\n"
    )
    report = read_colcon_log(scan_workspace(ROOT), log)
    assert report.summary is not None and report.summary.finished == 1
    assert report.summary.failed is None and report.diagnostics == ()
    assert report.packages[0].state == "finished"


def test_compiler_paths_require_unambiguous_workspace_evidence(tmp_path: Path) -> None:
    (tmp_path / "src/build_probe/src").mkdir(parents=True)
    (tmp_path / "src/build_probe/src/main.cpp").write_text("int main() {}\n")
    (tmp_path / "src/build_probe/package.xml").write_bytes(
        (ROOT / "src/build_probe/package.xml").read_bytes()
    )
    (tmp_path / "src/main.cpp").write_text("int main() {}\n")
    (tmp_path / "redirect.cpp").symlink_to(CPP)
    log = tmp_path / "console.log"
    log.write_text(
        "--- output: build_probe\n"
        "src/main.cpp:1:1: error: ambiguous path\n"
        "redirect.cpp:1:1: error: symlink\n"
        "../src/main.cpp:1:1: error: parent traversal\n"
        "---\n"
        "src/main.cpp:1:1: warning: workspace relative\n"
    )
    report = read_colcon_log(scan_workspace(tmp_path), log)
    assert [
        item.source.path if item.source else None for item in report.diagnostics
    ] == [None, None, None, "src/main.cpp"]


def test_bounds_and_rejects_non_text_and_extra_invocations(tmp_path: Path) -> None:
    log = tmp_path / "console.log"
    log.write_text("a" * 4097 + "\n" + "tool.cc:1: warning: bounded output\n" * 510)
    report = read_colcon_log(scan_workspace(ROOT), log)
    assert report.truncated and len(report.diagnostics) == 500
    assert report.diagnostics[0].log_line == 2
    for content, error in (
        (b"\0", "plain text"),
        (b"a" * (2 * 1024 * 1024 + 1), "scan limit"),
        (b"Summary: 0 packages finished [0.2s]\n" * 2, "one colcon invocation"),
    ):
        log.write_bytes(content)
        with pytest.raises(ValueError, match=error):
            read_colcon_log(scan_workspace(ROOT), log)
    alias = tmp_path / "alias.log"
    alias.symlink_to(log)
    with pytest.raises(OSError):
        read_colcon_log(scan_workspace(ROOT), alias)
