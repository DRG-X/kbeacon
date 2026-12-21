"""Regression checks for Nav2 comparison reporting without running Docker."""

import importlib.util
import json
import subprocess
import sys
from pathlib import Path
from unittest.mock import Mock

import pytest

_SCRIPT = Path(__file__).resolve().parents[3] / "docker/compare-nav2-observers.py"
_SPEC = importlib.util.spec_from_file_location("nav2_comparison", _SCRIPT)
assert _SPEC is not None and _SPEC.loader is not None
comparison = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(comparison)

REPORT = {
    "samples": 16,
    "max_errors": 0,
    "max_warnings": 3,
    "observer_cpu_mean_percent": 6.636,
    "observer_cpu_max_percent": 12.577,
    "observer_rss_max_bytes": 101679104,
    "clock_mean_hz": 330.156,
    "clock_min_hz": 328.125,
    "stream_min_hz": {"/clock": 321, "/scan": 0, "/tf": 30},
    "active_streams": False,
    "demoted_topics": ["/scan"],
    "scan_demoted_samples": 15,
    "navigation_smoke": {"status": "succeeded", "odom_displacement_m": 0.425},
}


@pytest.mark.parametrize(
    "failure", [comparison.PRE_OBSERVER_TIMEOUT, comparison.PRE_OBSERVER_GAZEBO_EXIT]
)
def test_gazebo_startup_failure_retries_once(monkeypatch, tmp_path, failure):
    message = "[ERROR] [gz-5]: process has died [cmd 'gz sim'].\n"
    stderr = message + failure
    process = subprocess.CompletedProcess([], 1, "", stderr)
    run = Mock(return_value=process)
    monkeypatch.setattr(comparison.subprocess, "run", run)
    with pytest.raises(comparison.IncompleteMeasurement) as caught:
        comparison.measure(
            tmp_path, reuse_image=False, configured=True, phase_profile=False
        )
    assert caught.value.reason == "gazebo_startup"
    assert caught.value.attempts == run.call_count == 2
    assert run.call_args_list[0].kwargs["env"]["ROSLENS_NAV2_USE_LOCAL_IMAGE"] == "0"
    assert run.call_args_list[1].kwargs["env"]["ROSLENS_NAV2_USE_LOCAL_IMAGE"] == "1"


def test_over_budget_report_is_preserved(monkeypatch, tmp_path):
    process = subprocess.CompletedProcess([], 1, json.dumps(REPORT), "")
    run = Mock(return_value=process)
    monkeypatch.setattr(comparison.subprocess, "run", run)
    measurement = comparison.measure(
        tmp_path, reuse_image=True, configured=True, phase_profile=False
    )
    assert measurement == (REPORT, 0)
    assert run.call_count == 1


def test_fixture_timeout_is_not_retried(monkeypatch, tmp_path):
    run = Mock(side_effect=subprocess.TimeoutExpired("nav2", 600))
    monkeypatch.setattr(comparison.subprocess, "run", run)
    with pytest.raises(comparison.IncompleteMeasurement) as caught:
        comparison.measure(
            tmp_path, reuse_image=True, configured=True, phase_profile=False
        )
    assert caught.value.reason == "fixture_timeout"
    assert caught.value.attempts == run.call_count == 1


@pytest.mark.parametrize("incomplete", [True, False])
def test_comparison_records_every_completed_slot(monkeypatch, capsys, incomplete):
    result = (REPORT, 0)
    last = (
        comparison.IncompleteMeasurement("gazebo_startup", 2, 1)
        if incomplete
        else result
    )
    archive = Mock(stdout=b"")
    monkeypatch.setattr(comparison.subprocess, "run", Mock(return_value=archive))
    monkeypatch.setattr(
        comparison.subprocess, "check_output", Mock(return_value="e123456\n")
    )
    monkeypatch.setattr(
        comparison, "measure", Mock(side_effect=[result, result, result, last])
    )
    monkeypatch.setattr(sys, "argv", [str(_SCRIPT), "a123456", "--configured"])

    assert comparison.main() == int(incomplete)
    _, marker, final = capsys.readouterr().out.rpartition("\n{")
    assert marker
    report = json.loads("{" + final)
    assert len(report["samples"]["baseline"]) == 2
    assert len(report["samples"]["candidate"]) == (1 if incomplete else 2)
    assert report["samples"]["candidate"][0]["clock_min_hz"] == 328.125
    for key in (
        "stream_min_hz",
        "active_streams",
        "demoted_topics",
        "scan_demoted_samples",
    ):
        assert report["samples"]["candidate"][0][key] == REPORT[key]
    if incomplete:
        assert report["status"] == "incomplete"
        assert report["failed_measurement"] == {
            "slot": 4,
            "variant": "candidate",
            "reason": "gazebo_startup",
            "attempts": 2,
            "returncode": 1,
        }
        assert report["median_mean_cpu_percent"] is None
    else:
        assert report["status"] == "complete"
        assert report["failed_measurement"] is None
        assert report["median_mean_cpu_percent"] == {
            "baseline": 6.636,
            "candidate": 6.636,
        }
