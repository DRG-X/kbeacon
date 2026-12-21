"""Verify procfs resource evidence in both ROS snapshot entry points."""

import queue
import subprocess
import sys
from pathlib import Path

from lens_core.models import Snapshot
from lens_core.rules import evaluate_snapshot
from live_rules import require_isolation
from verify import stop
from verify_timing import lines_from


def check(snapshot: Snapshot, expected_total: int) -> None:
    host = snapshot.host
    assert host.memory_total_bytes == expected_total
    assert host.memory_bytes is not None and 0 <= host.memory_bytes <= expected_total
    assert host.cpu_percent is not None and 0 <= host.cpu_percent <= 100
    assert host.swap_used_bytes is not None and host.swap_total_bytes is not None
    assert host.swap_used_bytes <= host.swap_total_bytes
    assert host.load_average is not None and all(
        value >= 0 for value in host.load_average
    )
    assert any(item.name == "lo" for item in host.interfaces)


def verify_quota() -> None:
    command = [sys.executable, "-m", "lens_agent.live", "--discovery-seconds", "0"]
    with subprocess.Popen(command, stdout=subprocess.PIPE, text=True) as observer:
        try:
            assert observer.stdout is not None
            samples = lines_from(observer.stdout)

            def sample() -> Snapshot:
                line = samples.get(timeout=6)
                assert line is not None
                return Snapshot.model_validate_json(line)

            initial = sample()
            quota = initial.host.observer_cpu_quota_cores
            assert quota is not None and 0 < quota <= 2, (
                "Expected a readable CPU quota of at most two cores"
            )
            assert initial.host.observer_cpu_throttled_periods is None
            burn = "from time import monotonic\nend = monotonic() + 3\nwhile monotonic() < end: pass"
            workers = [
                subprocess.Popen([sys.executable, "-c", burn])
                for _ in range(int(quota) + 1)
            ]
            try:
                for _ in range(5):
                    observed = sample()
                    scoped = [
                        item
                        for item in evaluate_snapshot(observed)
                        if item.rule_id == "PERF-007"
                        and item.entities == ["observer cgroup"]
                    ]
                    if scoped:
                        assert observed.host.observer_cpu_throttled_periods
                        break
                else:
                    raise AssertionError(
                        "No throttle delta appeared in the measured CPU cgroup"
                    )
            finally:
                for worker in workers:
                    worker.wait(timeout=6)
            for _ in range(5):
                if sample().host.observer_cpu_throttled_periods == 0:
                    break
            else:
                raise AssertionError(
                    "Throttle counters kept increasing after the workload exited"
                )
        finally:
            stop(observer)
    print(
        f"{observed.ros_distro} {observed.rmw} observed {observed.host.observer_cpu_throttled_periods} "
        f"throttled periods at the visible {quota:g}-core quota and recovered to zero",
        flush=True,
    )


def main() -> None:
    require_isolation()
    if sys.argv[1:] == ["--throttle"]:
        verify_quota()
        return
    total = next(
        line
        for line in Path("/proc/meminfo").read_text().splitlines()
        if line.startswith("MemTotal:")
    )
    expected_total = int(total.split()[1]) * 1024
    one_shot = Snapshot.model_validate_json(
        subprocess.check_output(
            [sys.executable, "-m", "lens_agent.snapshot", "--discovery-seconds", "1"],
            timeout=10,
        )
    )
    check(one_shot, expected_total)
    with subprocess.Popen(
        [sys.executable, "-m", "lens_agent.live", "--discovery-seconds", "0"],
        stdout=subprocess.PIPE,
        text=True,
    ) as process:
        try:
            assert process.stdout is not None
            lines: queue.Queue[str | None] = lines_from(process.stdout)
            first = lines.get(timeout=10)
            second = lines.get(timeout=10)
            assert first is not None and second is not None
            assert Snapshot.model_validate_json(first).host.cpu_percent is None
            live = Snapshot.model_validate_json(second)
            check(live, expected_total)
        finally:
            stop(process)
    print(
        f"{live.ros_distro} {live.rmw} one-shot and live procfs evidence verified",
        flush=True,
    )


if __name__ == "__main__":
    main()
