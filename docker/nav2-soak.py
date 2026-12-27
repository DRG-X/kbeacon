#!/usr/bin/env python3
"""Run one continuous KBeacon Nav2 trial and retain its local evidence."""

import argparse
import json
import os
import platform
import signal
import subprocess
import sys
import tempfile
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PROFILE = [
    "--autonomous-fixture",
    "--velocity-mux",
    "--payload-footprint",
    "--staged-bringup",
    "--amcl-transform-tolerance",
    "0.09",
    "--simulated-lidar-rate",
    "20",
    "--check-resources",
    "--include-snapshot",
    "--report-events",
]


def timestamp():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def capture(*command):
    return subprocess.check_output(
        command, cwd=ROOT, text=True, stderr=subprocess.STDOUT, timeout=30
    ).strip()


def save(path, content):
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_text(content, encoding="utf-8")
    temporary.replace(path)


def record(state, sample):
    if state.get("last_sample", sample)["observer_pid"] != sample["observer_pid"]:
        raise RuntimeError("The observer PID changed during the trial.")
    state["last_sample"] = sample
    if sample["phase"] != "measurement":
        state["warmup_samples"] += 1
        return
    state["samples"] += 1
    if sample["cpu_percent"] is not None and sample["cpu_percent"] >= 5:
        state["cpu_overruns"] += 1
    for name in ("cpu_percent", "rss_bytes", "bandwidth_bytes_s"):
        value = sample[name]
        if value is None:
            continue
        peak = state["peaks"].get(name)
        if peak is None or peak["value"] < value:
            state["peaks"][name] = {"value": value, "timestamp": sample["timestamp"]}
    for topic, hz in sample["hz"].items():
        minimum = state["minimum_hz"]
        minimum[topic] = min(hz, minimum.get(topic, hz))
    for topic in sample["demoted_topics"]:
        state["demoted_samples"][topic] += 1
    for finding in sample.get("findings", []):
        state["finding_counts"][finding["rule"]] += 1


def verdict(result, state, exit_code):
    seconds = state["target_seconds"]
    samples = state["samples"]
    if (
        not result
        or not samples
        or result["measurement_seconds"] != seconds
        or result["elapsed_seconds"] < seconds
        or result["samples"] != samples
        or result["observer_cpu_samples"] != samples
        or result["observer_rss_samples"] != samples
        or result["navigation_smoke"]["status"] != "succeeded"
        or result["profiled"]
    ):
        return "incomplete"
    if exit_code != 0:
        return "failed"
    return "passed"


def report(directory, state):
    state["updated_utc"] = timestamp()
    save(directory / "report.json", json.dumps(state, indent=2) + "\n")
    lines = [
        "# KBeacon Nav2 "
        + ("24-hour soak" if state["target_seconds"] == 86400 else "short check"),
        "",
        "**" + state["status"].upper() + "**",
        "",
        f"Started {state['started_utc']}  ",
        f"Updated {state['updated_utc']}  ",
        f"Revision `{state.get('revision', 'unavailable')}`  ",
        f"Target {state['target_seconds']:,} measured seconds after warmup  ",
        f"Measured observations {state['samples']:,}  ",
        f"CPU observations at or above 5% {state['cpu_overruns']:,}  ",
        f"Warmup observations {state['warmup_samples']:,}  ",
    ]
    if state.get("error"):
        lines.extend(["", state["error"]])
    if state.get("last_sample"):
        last = state["last_sample"]
        lines.extend(
            [
                "",
                f"Last observer sample {last['timestamp']} · PID {last['observer_pid']} · {last['phase']}",
            ]
        )
    if state["peaks"]:
        lines.extend(["", "| Peak | Value | Time |", "| --- | ---: | --- |"])
        for name, peak in state["peaks"].items():
            lines.append(f"| {name} | {peak['value']:,.3f} | {peak['timestamp']} |")
        for name, key in (
            ("Minimum Hz", "minimum_hz"),
            ("Demoted observations", "demoted_samples"),
            ("Finding occurrences", "finding_counts"),
        ):
            entries = ", ".join(
                f"{topic} {value}" for topic, value in sorted(state[key].items())
            )
            lines.extend(["", f"**{name}**  ", entries or "None"])
    if state.get("result") and state["status"] in {"failed", "passed"}:
        result = state["result"]
        lines.extend(
            [
                "",
                "## Final measurements",
                "",
                f"Mission {result['navigation_smoke']['status']} over {result['elapsed_seconds']:,} measured seconds.",
                "",
                "| Gate | Measured | Required |",
                "| --- | ---: | --- |",
                f"| Peak CPU | {result['observer_cpu_max_percent']:.4f}% | < 5% of one core |",
                f"| Mean CPU | {result['observer_cpu_mean_percent']:.3f}% | Informational |",
                f"| Peak RSS | {result['observer_rss_max_bytes']:,} bytes | ≤ 150,000,000 bytes |",
                f"| RSS growth | {result['observer_rss_peak_growth_percent']:.3f}% | {'≤ 5%' if state['target_seconds'] == 86400 else 'Informational'} |",
                f"| All required streams active | {result['active_streams']} | True |",
                f"| Demoted topics | {len(result['demoted_topics'])} | 0 |",
                f"| Maximum errors | {result['max_errors']} | 0 |",
                f"| Maximum warnings | {result['max_warnings']} | ≤ 3 |",
            ]
        )
    lines.extend(
        [
            "",
            "See `observations.jsonl` for each sample, `run.log` for build and simulation output, and `report.json` for machine-readable results. A completed run also saves `last-snapshot.json`.",
            "",
        ]
    )
    save(directory / "REPORT.md", "\n".join(lines))


def stop(process, directory):
    if process.poll() is None:
        os.killpg(process.pid, signal.SIGTERM)
        try:
            process.wait(timeout=15)
        except subprocess.TimeoutExpired:
            os.killpg(process.pid, signal.SIGKILL)
            process.wait()
    cidfile = directory / "container.id"
    if cidfile.exists():
        container = cidfile.read_text().strip()
        if container:
            subprocess.run(
                ["docker", "stop", "--time", "10", container],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=30,
            )


def run(directory, state, short):
    state["revision"] = capture("git", "rev-parse", "HEAD")
    if capture("git", "status", "--porcelain"):
        raise RuntimeError("Use a clean KBeacon checkout for reproducible evidence.")
    state["host"] = platform.platform()
    state["docker"] = capture(
        "docker",
        "info",
        "--format",
        "{{.ServerVersion}} {{.Architecture}} CPUs={{.NCPU}} RAM={{.MemTotal}}",
    )
    state["uv"] = capture("uv", "--version")
    command = [
        "bash",
        "docker/test-nav2.sh",
        *PROFILE,
        "--full-refresh" if short else "--soak",
    ]
    state["command"] = command
    environment = dict(os.environ, KBEACON_NAV2_CIDFILE=str(directory / "container.id"))
    state["status"] = "running"
    report(directory, state)
    with (
        (directory / "run.log").open("w", buffering=1) as log,
        (directory / "observations.jsonl").open("w", buffering=1) as events,
    ):
        process = subprocess.Popen(
            command,
            cwd=ROOT,
            env=environment,
            text=True,
            errors="replace",
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            start_new_session=True,
        )
        try:
            for line in process.stdout:
                if line.startswith("KBEACON_SAMPLE "):
                    event = line.removeprefix("KBEACON_SAMPLE ")
                    sample = json.loads(event)
                    events.write(event)
                    record(state, sample)
                    if (
                        state["samples"] % 60 == 1
                        or state["warmup_samples"] == 1
                        and not state["samples"]
                    ):
                        report(directory, state)
                    continue
                if line.startswith("KBEACON_RESULT "):
                    result = json.loads(line.removeprefix("KBEACON_RESULT "))
                    save(
                        directory / "last-snapshot.json",
                        json.dumps(result.pop("last_snapshot"), indent=2) + "\n",
                    )
                    state["result"] = result
                    continue
                if line.startswith("Nav2 image "):
                    state["image"] = line.split()[-1]
                log.write(timestamp() + " " + line)
                print(line, end="", flush=True)
            state["exit_code"] = process.wait()
        finally:
            if process.poll() is None:
                stop(process, directory)
    if capture("git", "rev-parse", "HEAD") != state["revision"] or capture(
        "git", "status", "--porcelain"
    ):
        raise RuntimeError("The checkout changed during the run.")
    state["status"] = verdict(state.get("result"), state, state["exit_code"])
    if state["status"] == "incomplete":
        state["error"] = (
            "The fixture did not produce a complete measurement. See run.log."
        )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--short",
        action="store_true",
        help="run the 70-second qualification instead of the 24-hour soak",
    )
    parser.add_argument(
        "--output",
        type=Path,
        default=Path.home() / "kbeacon-soaks",
        help="parent for a unique evidence directory outside the checkout",
    )
    args = parser.parse_args()
    output = args.output.expanduser().resolve()
    if output.is_relative_to(ROOT):
        parser.error("Choose an output directory outside the checkout.")
    output.mkdir(parents=True, exist_ok=True)
    directory = Path(
        tempfile.mkdtemp(
            prefix=datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ-"), dir=output
        )
    )
    print(f"Evidence directory {directory}", flush=True)
    state = {
        "started_utc": timestamp(),
        "status": "incomplete",
        "target_seconds": 70 if args.short else 86400,
        "samples": 0,
        "cpu_overruns": 0,
        "warmup_samples": 0,
        "peaks": {},
        "minimum_hz": {},
        "demoted_samples": Counter(),
        "finding_counts": Counter(),
    }

    def interrupt(signum, frame):
        raise KeyboardInterrupt

    signal.signal(signal.SIGTERM, interrupt)
    if signal.getsignal(signal.SIGHUP) != signal.SIG_IGN:
        signal.signal(signal.SIGHUP, interrupt)
    try:
        run(directory, state, args.short)
    except KeyboardInterrupt:
        state.update(status="interrupted", error="The runner received a stop signal.")
    except (
        OSError,
        RuntimeError,
        subprocess.SubprocessError,
        ValueError,
        KeyError,
    ) as error:
        message = getattr(error, "output", None) or str(error)
        state.update(status="incomplete", error=message.strip())
    finally:
        report(directory, state)
        print((directory / "REPORT.md").read_text())
        print(f"Evidence directory {directory}")
    return 0 if state["status"] == "passed" else 1


if __name__ == "__main__":
    sys.exit(main())
