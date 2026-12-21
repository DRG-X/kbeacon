"""Compare observer CPU on one runner and one isolated Nav2 image."""

import argparse
import json
import os
import re
import statistics
import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[1]
GAZEBO_EXIT = re.compile(r"(?m)^\[ERROR\] \[gz-\d+\]: process has died\b.*\bgz sim\b")
PRE_OBSERVER_GAZEBO_EXIT = "Gazebo exited before observer startup"
PRE_OBSERVER_TIMEOUT = (
    "Timed out waiting for odometry, simulation time, and AMCL pose subscription"
)


class IncompleteMeasurement(RuntimeError):
    def __init__(self, reason: str, attempts: int, returncode: int | None) -> None:
        super().__init__(f"No complete Nav2 measurement ({reason})")
        self.reason = reason
        self.attempts = attempts
        self.returncode = returncode


def measure(
    checkout: Path,
    *,
    reuse_image: bool,
    configured: bool,
    phase_profile: bool,
    full_refresh: bool = False,
) -> tuple[dict, int]:
    args = ["--phase-profile" if phase_profile else "--check-resources"]
    if full_refresh:
        args.append("--full-refresh")
    if configured:
        args.extend(
            (
                "--autonomous-fixture",
                "--velocity-mux",
                "--payload-footprint",
                "--staged-bringup",
                "--amcl-transform-tolerance",
                "0.09",
                "--simulated-lidar-rate",
                "20",
            )
        )
    for attempt in range(2):
        try:
            result = subprocess.run(
                ["bash", str(checkout / "docker/test-nav2.sh"), *args],
                cwd=checkout,
                env={
                    **os.environ,
                    "ROSLENS_NAV2_USE_LOCAL_IMAGE": str(int(reuse_image)),
                },
                text=True,
                capture_output=True,
                timeout=600,
            )
        except subprocess.TimeoutExpired as error:
            for output in (error.stdout, error.stderr):
                if isinstance(output, bytes):
                    output = output.decode(errors="replace")
                if output:
                    print(output, end="", flush=True)
            raise IncompleteMeasurement("fixture_timeout", attempt + 1, None) from error
        # A legitimate over-budget run exits 1 and supplies complete JSON.
        _, marker, report = ("\n" + result.stdout).rpartition("\n{")
        if result.returncode in (0, 1) and marker:
            try:
                parsed = json.loads("{" + report)
            except json.JSONDecodeError:
                parsed = {}
            if "observer_cpu_max_percent" in parsed:
                if full_refresh and not (
                    parsed.get("measurement_seconds") == 70
                    and parsed.get("elapsed_seconds", 0) >= 70
                ):
                    raise IncompleteMeasurement(
                        "short_refresh", attempt + 1, result.returncode
                    )
                return parsed, attempt

        print(result.stdout, end="", flush=True)
        print(result.stderr, end="", flush=True)
        gazebo_startup_failed = (
            configured
            and result.returncode == 1
            and "Navigation smoke mission succeeded:" not in result.stdout
            and (
                PRE_OBSERVER_GAZEBO_EXIT in result.stderr
                or PRE_OBSERVER_TIMEOUT in result.stderr
            )
            and GAZEBO_EXIT.search(result.stderr) is not None
        )
        if attempt or not gazebo_startup_failed:
            reason = "gazebo_startup" if gazebo_startup_failed else "missing_report"
            raise IncompleteMeasurement(reason, attempt + 1, result.returncode)
        print(
            "Gazebo exited before observer startup. Retrying once with the same image.",
            flush=True,
        )
        reuse_image = True
    raise AssertionError("Measurement attempt loop did not return or raise")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("baseline", help="Git commit SHA for the comparison")
    parser.add_argument(
        "--configured",
        action="store_true",
        help="use the staged payload mission and lidar settings from the soak fixture",
    )
    parser.add_argument(
        "--phase-profile",
        action="store_true",
        help="record diagnostic CPU phases alongside the comparison",
    )
    parser.add_argument(
        "--full-refresh",
        action="store_true",
        help="compare two unprofiled configured observers over a full refresh cycle",
    )
    args = parser.parse_args()
    if args.full_refresh and (args.phase_profile or not args.configured):
        parser.error("--full-refresh needs --configured without --phase-profile")
    baseline = args.baseline
    if re.fullmatch(r"[0-9a-f]{7,40}", baseline) is None:
        parser.error("Use a Git commit SHA for the baseline")
    with TemporaryDirectory(prefix="roslens-nav2-comparison-") as directory:
        archive = subprocess.run(
            ["git", "archive", baseline], cwd=ROOT, capture_output=True, check=True
        )
        subprocess.run(
            ["tar", "-xf", "-"], cwd=directory, input=archive.stdout, check=True
        )
        records: dict[str, list[dict]] = {"baseline": [], "candidate": []}
        failure = None
        for slot, label in enumerate(
            ("candidate", "baseline", "baseline", "candidate"), start=1
        ):
            print(f"Measuring {label} ({slot}/4)", flush=True)
            checkout = ROOT if label == "candidate" else Path(directory)
            try:
                report, startup_retries = measure(
                    checkout,
                    reuse_image=slot > 1,
                    configured=args.configured,
                    phase_profile=args.phase_profile,
                    full_refresh=args.full_refresh,
                )
            except IncompleteMeasurement as error:
                failure = {
                    "slot": slot,
                    "variant": label,
                    "reason": error.reason,
                    "attempts": error.attempts,
                    "returncode": error.returncode,
                }
                break
            records[label].append(
                {
                    "samples": report["samples"],
                    "errors": report["max_errors"],
                    "warnings": report["max_warnings"],
                    "mean_cpu_percent": report["observer_cpu_mean_percent"],
                    "peak_cpu_percent": report["observer_cpu_max_percent"],
                    "peak_rss_bytes": report["observer_rss_max_bytes"],
                    "clock_hz": report["clock_mean_hz"],
                    "startup_retries": startup_retries,
                }
            )
            for field in (
                "stream_min_hz",
                "active_streams",
                "scan_demoted_samples",
                "demoted_topics",
                "elapsed_seconds",
                "measurement_seconds",
                "graph_cache",
                "shared_native_intake",
                "lean_executor",
                "native_graph_scan",
            ):
                if field in report:
                    records[label][-1][field] = report[field]
            if "clock_min_hz" in report:
                records[label][-1]["clock_min_hz"] = report["clock_min_hz"]
            if args.configured:
                mission = report["navigation_smoke"]
                records[label][-1]["goal_status"] = mission["status"]
                records[label][-1]["odom_displacement_m"] = mission[
                    "odom_displacement_m"
                ]
            if args.phase_profile:
                records[label][-1]["phase_profile"] = report["phase_profile"]
            print(json.dumps(records[label][-1]), flush=True)
        print(
            json.dumps(
                {
                    "baseline_sha": baseline,
                    "candidate_sha": subprocess.check_output(
                        ["git", "rev-parse", "HEAD"], cwd=ROOT, text=True
                    ).strip(),
                    "status": "complete" if failure is None else "incomplete",
                    "failed_measurement": failure,
                    "samples": records,
                    "median_mean_cpu_percent": {
                        label: statistics.median(
                            run["mean_cpu_percent"] for run in runs
                        )
                        for label, runs in records.items()
                    }
                    if failure is None
                    else None,
                },
                indent=2,
            )
        )
    return int(failure is not None)


if __name__ == "__main__":
    raise SystemExit(main())
