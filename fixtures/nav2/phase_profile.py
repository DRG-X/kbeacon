"""Attribute observer CPU during warmup and measurement of the Nav2 fixture."""

import gc
import json
import signal
import sys
import threading
import time
from collections.abc import Callable
from functools import wraps
from typing import ParamSpec, TypeVar

P = ParamSpec("P")
R = TypeVar("R")


class PhaseProfile:
    def __init__(self) -> None:
        self.started: tuple[int, int, int] | None = None
        self.counts: dict[str, int] = {}
        self.cpu: dict[str, int] = {}
        self._observer_thread = threading.get_ident()
        self._previous_cpu: dict[str, int] = {}
        self._previous_clock: tuple[int, int, int] | None = None
        self._gc_started: int | None = None
        self._gc_ns = [0, 0, 0]
        self._peak_windows: list[dict] = []
        self._first_scan_demotion: dict | None = None

    def start(self, _signal: int, _frame: object) -> None:
        self.started = (
            time.monotonic_ns(),
            time.process_time_ns(),
            time.thread_time_ns(),
        )
        self._previous_clock = self.started

    def collection(self, phase: str, info: dict[str, int]) -> None:
        if self.started is None or threading.get_ident() != self._observer_thread:
            return
        if phase == "start":
            self._gc_started = time.thread_time_ns()
        elif self._gc_started is not None:
            self._gc_ns[info["generation"]] += time.thread_time_ns() - self._gc_started
            self._gc_started = None

    def checkpoint(self, cpu_percent: float | None, demoted: list[str]) -> None:
        if self.started is None or self._previous_clock is None:
            return
        last_wall, last_cpu, last_thread = self._previous_clock
        now = time.monotonic_ns()
        process_cpu = time.process_time_ns()
        thread_cpu = time.thread_time_ns()
        window = {
            "elapsed_ns": now - self.started[0],
            "window_ns": now - last_wall,
            "cpu_percent": cpu_percent,
            "demoted_topics": demoted,
            "other_threads_cpu_ns": max(
                0, process_cpu - last_cpu - (thread_cpu - last_thread)
            ),
            "gc_ns_by_generation": self._gc_ns,
            "phase_cpu_ns": {
                name: total - self._previous_cpu.get(name, 0)
                for name, total in self.cpu.items()
            },
        }
        if "/scan" in demoted and self._first_scan_demotion is None:
            self._first_scan_demotion = window
        if cpu_percent is not None:
            self._peak_windows.append(window)
            self._peak_windows.sort(key=lambda item: item["cpu_percent"], reverse=True)
            del self._peak_windows[5:]
        self._previous_clock = (now, process_cpu, thread_cpu)
        self._previous_cpu = self.cpu.copy()
        self._gc_ns = [0, 0, 0]

    def track(self, name: str, function: Callable[P, R]) -> Callable[P, R]:
        @wraps(function)
        def timed(*args: P.args, **kwargs: P.kwargs) -> R:
            if self.started is None:
                return function(*args, **kwargs)
            start = time.thread_time_ns()
            try:
                return function(*args, **kwargs)
            finally:
                self.cpu[name] = self.cpu.get(name, 0) + time.thread_time_ns() - start
                self.counts[name] = self.counts.get(name, 0) + 1

        return timed

    def report(self) -> dict[str, object]:
        if self.started is None:
            raise RuntimeError("The Nav2 fixture did not start phase profiling")
        wall_ns, process_ns, thread_ns = self.started
        elapsed = time.monotonic_ns() - wall_ns
        process_cpu = time.process_time_ns() - process_ns
        thread_cpu = time.thread_time_ns() - thread_ns
        return {
            "elapsed_ns": elapsed,
            "observer_process_cpu_ns": process_cpu,
            "observer_thread_cpu_ns": thread_cpu,
            "other_threads_cpu_ns": max(0, process_cpu - thread_cpu),
            "first_scan_demotion": self._first_scan_demotion,
            "peak_windows": self._peak_windows,
            "phases": {
                name: {"thread_cpu_ns": cpu, "calls": self.counts[name]}
                for name, cpu in self.cpu.items()
            },
        }


def main() -> None:
    from lens_agent import live, snapshot

    profile = PhaseProfile()
    signal.signal(signal.SIGUSR1, profile.start)
    live.capture_graph = profile.track("graph", live.capture_graph)
    snapshot._collect_endpoints = profile.track(
        "graph_endpoints", snapshot._collect_endpoints
    )
    snapshot._collect_nodes = profile.track("graph_nodes", snapshot._collect_nodes)
    live.SingleThreadedExecutor.spin_once = profile.track(
        "executor", live.SingleThreadedExecutor.spin_once
    )
    live.NodeReader.pulse = profile.track("service_poll", live.NodeReader.pulse)
    live.HostReader.read = profile.track("host_resources", live.HostReader.read)
    live.ProcessReader.update = profile.track(
        "process_resources", live.ProcessReader.update
    )
    live.TopicSampler.reconcile = profile.track(
        "subscriptions", live.TopicSampler.reconcile
    )
    live.TopicSampler.update_snapshot = profile.track(
        "topic_stats", live.TopicSampler.update_snapshot
    )
    live.TopicSampler.drain_pumps = profile.track(
        "sample_drain", live.TopicSampler.drain_pumps
    )
    live.TopicSampler._receive = profile.track(
        "sampling_callbacks", live.TopicSampler._receive
    )
    serialize = profile.track("serialization", live.Snapshot.model_dump_json)

    def dump(snapshot, *args, **kwargs):
        monitoring = snapshot.monitoring
        if monitoring is not None:
            profile.checkpoint(monitoring.cpu_percent, monitoring.demoted_topics)
        return serialize(snapshot, *args, **kwargs)

    live.Snapshot.model_dump_json = dump
    gc.callbacks.append(profile.collection)
    try:
        live.main()
    finally:
        gc.callbacks.remove(profile.collection)
        if profile.started is not None:
            print(
                "ROSLENS_PHASE_PROFILE " + json.dumps(profile.report()), file=sys.stderr
            )


if __name__ == "__main__":
    main()
