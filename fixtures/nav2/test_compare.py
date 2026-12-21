"""Distinguish a confirmed pre-observer crash from a measured resource failure."""

import runpy
import subprocess
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[2] / "docker/compare-nav2-observers.py"
PRE_OBSERVER_FAILURE = (
    "[ERROR] [gz-5]: process has died [pid 57, exit code 255, cmd 'gz sim -r -s simulation.sdf'].\n"
    "RuntimeError: Timed out waiting for odometry, simulation time, and AMCL pose subscription\n"
)


@pytest.mark.parametrize(
    ("first", "retry", "configured"),
    [
        (subprocess.CompletedProcess([], 1, "", PRE_OBSERVER_FAILURE), True, True),
        (subprocess.CompletedProcess([], 1, "", PRE_OBSERVER_FAILURE), False, False),
        (subprocess.CompletedProcess([], 1, "", "mission timeout"), False, True),
        (
            subprocess.CompletedProcess(
                [],
                1,
                "Navigation smoke mission succeeded: success\n",
                PRE_OBSERVER_FAILURE,
            ),
            False,
            True,
        ),
    ],
)
def test_retries_only_confirmed_simulator_failure(
    monkeypatch, first, retry, configured
):
    calls = []

    def run(command, **options):
        calls.append((command, options["env"]["ROSLENS_NAV2_USE_LOCAL_IMAGE"]))
        if len(calls) == 1:
            return first
        return subprocess.CompletedProcess(
            [], 1, 'warmup\n{\n  "observer_cpu_max_percent": 20\n}\n', ""
        )

    measure = runpy.run_path(str(SCRIPT))["measure"]
    monkeypatch.setattr(subprocess, "run", run)
    if retry:
        report, attempts = measure(
            SCRIPT.parent, reuse_image=False, configured=configured, phase_profile=True
        )
        assert report["observer_cpu_max_percent"] == 20
        assert attempts == 1
        assert [reuse for _, reuse in calls] == ["0", "1"]
        assert all("--phase-profile" in command for command, _ in calls)
        assert all("--check-resources" not in command for command, _ in calls)
    else:
        with pytest.raises(RuntimeError, match="No complete"):
            measure(
                SCRIPT.parent,
                reuse_image=False,
                configured=configured,
                phase_profile=False,
            )
        assert len(calls) == 1


@pytest.mark.parametrize("seconds", [15, 70])
def test_full_refresh_rejects_short_evidence(monkeypatch, seconds):
    def run(command, **options):
        assert "--full-refresh" in command
        assert "--check-resources" in command
        assert "--simulated-lidar-rate" in command
        return subprocess.CompletedProcess(
            [],
            1,
            'warmup\n{"observer_cpu_max_percent": 8, '
            f'"measurement_seconds": {seconds}, "elapsed_seconds": {seconds}.1}}\n',
            "",
        )

    measure = runpy.run_path(str(SCRIPT))["measure"]
    monkeypatch.setattr(subprocess, "run", run)
    options = dict(
        reuse_image=False, configured=True, phase_profile=False, full_refresh=True
    )
    if seconds < 70:
        with pytest.raises(RuntimeError, match="short_refresh"):
            measure(SCRIPT.parent, **options)
    else:
        report, retries = measure(SCRIPT.parent, **options)
        assert report["observer_cpu_max_percent"] == 8
        assert retries == 0
