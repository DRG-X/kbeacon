"""Attribute observer thread CPU during the measurement window of the Nav2 fixture."""

import json
import signal
import sys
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

    def start(self, _signal: int, _frame: object) -> None:
        self.started = (
            time.monotonic_ns(),
            time.process_time_ns(),
            time.thread_time_ns(),
        )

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
    live.Snapshot.model_dump_json = profile.track(
        "serialization", live.Snapshot.model_dump_json
    )
    try:
        live.main()
    finally:
        if profile.started is not None:
            print(
                "ROSLENS_PHASE_PROFILE " + json.dumps(profile.report()), file=sys.stderr
            )


if __name__ == "__main__":
    main()
