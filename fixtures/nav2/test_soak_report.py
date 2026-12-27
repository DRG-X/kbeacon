"""Exercise the host runner using a disposable fixture command and synthetic evidence."""

import json
import os
import shutil
import signal
import subprocess
import sys
import time
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[2] / "docker/nav2-soak.py"


@pytest.fixture
def trial(tmp_path):
    checkout = tmp_path / "checkout"
    docker = checkout / "docker"
    docker.mkdir(parents=True)
    shutil.copy(SCRIPT, docker)
    for name in ("docker", "uv"):
        stub = tmp_path / name
        stub.write_text("#!/bin/sh\necho test-version\n")
        stub.chmod(0o755)
    sample = {
        "timestamp": "2026-12-27T09:00:00Z",
        "phase": "measurement",
        "cpu_percent": 3.5,
        "rss_bytes": 100000000,
        "bandwidth_bytes_s": 100,
        "observer_pid": 42,
        "demoted_topics": [],
        "hz": {"/clock": 300, "/tf": 50, "/scan": 20},
        "findings": [{"rule": "GRAPH-007", "severity": "warning"}],
    }
    result = {
        "navigation_smoke": {"status": "succeeded"},
        "samples": 1,
        "measurement_seconds": 70,
        "elapsed_seconds": 70.1,
        "observer_cpu_samples": 1,
        "observer_rss_samples": 1,
        "observer_cpu_mean_percent": 3.5,
        "observer_cpu_max_percent": 3.5,
        "observer_rss_max_bytes": 100000000,
        "observer_rss_peak_growth_percent": 0,
        "active_streams": True,
        "demoted_topics": [],
        "max_errors": 0,
        "max_warnings": 1,
        "last_snapshot": {"source_id": "synthetic"},
        "profiled": False,
    }
    (docker / "test-nav2.sh").write_text(
        "set -eu\n"
        "echo Nav2 image synthetic\n"
        'echo "$@"\n'
        f"echo 'KBEACON_SAMPLE {json.dumps(sample)}'\n"
        'if [[ "$MODE" == interrupt ]]; then sleep 30; fi\n'
        f"echo 'KBEACON_RESULT {json.dumps(result)}'\n"
        'if [[ "$MODE" == fail ]]; then exit 1; fi\n'
    )
    for args in (
        ["init", "-q"],
        ["add", "docker"],
        [
            "-c",
            "user.name=Test",
            "-c",
            "user.email=test@example.com",
            "commit",
            "-qm",
            "fixture",
        ],
    ):
        subprocess.run(["git", *args], cwd=checkout, check=True)

    def launch(mode):
        args = [
            sys.executable,
            str(docker / SCRIPT.name),
            "--output",
            str(tmp_path / "reports"),
        ]
        if mode != "soak":
            args.append("--short")
        return subprocess.Popen(
            args,
            cwd=checkout,
            stdout=subprocess.PIPE,
            text=True,
            env={
                **os.environ,
                "MODE": mode,
                "PATH": f"{tmp_path}:{os.environ['PATH']}",
            },
        )

    return launch


@pytest.mark.parametrize(
    "mode, status",
    [
        ("short", "passed"),
        ("soak", "incomplete"),
        ("fail", "failed"),
        ("interrupt", "interrupted"),
    ],
)
def test_report_preserves_evidence(trial, mode, status):
    process = trial(mode)
    folder = Path(process.stdout.readline().strip().removeprefix("Evidence directory "))
    if mode == "interrupt":
        deadline = time.monotonic() + 10
        while time.monotonic() < deadline:
            path = folder / "report.json"
            if path.exists() and json.loads(path.read_text())["samples"]:
                break
            time.sleep(0.05)
        process.send_signal(signal.SIGTERM)
    process.communicate(timeout=15)
    assert process.returncode == (0 if status == "passed" else 1)
    report = json.loads((folder / "report.json").read_text())
    assert report["status"] == status
    assert report["minimum_hz"]["/scan"] == 20
    assert report["finding_counts"] == {"GRAPH-007": 1}
    assert status.upper() in (folder / "REPORT.md").read_text()
    assert json.loads((folder / "observations.jsonl").read_text())["observer_pid"] == 42
    assert ("--soak" if mode == "soak" else "--full-refresh") in (
        folder / "run.log"
    ).read_text()
    assert (folder / "last-snapshot.json").exists() == (mode != "interrupt")
