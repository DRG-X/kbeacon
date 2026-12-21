"""Best-effort Linux PID mapping and bounded resource measurements."""

from __future__ import annotations

import os
from collections import Counter
from pathlib import Path

from lens_core.models import ProcessCpuSample, Snapshot


class ProcessReader:
    def __init__(self) -> None:
        self._last_read: float | None = None
        self._nodes: dict[str, tuple[int, float]] = {}
        self._usage: dict[int, tuple[float, float | None, int]] = {}
        self._identity: dict[int, str] = {}
        self._cpu_samples: dict[str, tuple[ProcessCpuSample, ...]] = {}
        self._uncertain: set[str] = set()
        self._uid = os.getuid()
        self._page_size = os.sysconf("SC_PAGE_SIZE")
        self._ticks = os.sysconf("SC_CLK_TCK")

    def update(self, snapshot: Snapshot, now: float) -> None:
        counts = Counter(node.fqn for node in snapshot.nodes)
        unique = {name for name, count in counts.items() if count == 1}
        for name in self._nodes.keys() - unique:
            self._cpu_samples.pop(name, None)
            self._uncertain.add(name)
        elapsed = now - self._last_read if self._last_read is not None else None
        if elapsed is None or elapsed >= 5:
            self._scan(unique, elapsed)
            self._last_read = now
        for node in snapshot.nodes:
            candidate = self._nodes.get(node.fqn) if node.fqn in unique else None
            if candidate is not None:
                node.pid, node.pid_confidence = candidate
                _, node.cpu_percent, node.memory_bytes = self._usage[node.pid]
                node.cpu_samples = self._cpu_samples.get(node.fqn)

    def _scan(self, wanted: set[str], elapsed: float | None) -> None:
        candidates: dict[str, list[tuple[int, float]]] = {}
        usage = {}
        identities = {}
        if Path("/proc/self/stat").exists():
            for directory in Path("/proc").iterdir():
                if not directory.name.isdecimal():
                    continue
                pid = int(directory.name)
                if pid == os.getpid():
                    continue
                try:
                    if directory.stat().st_uid != self._uid:
                        continue
                    with (directory / "cmdline").open("rb") as command:
                        args = command.read(8192).decode(errors="replace").split("\0")
                    candidate = self._node_from_args(args)
                    if candidate is None or candidate[0] not in wanted:
                        continue
                    stat = (directory / "stat").read_text().rsplit(")", 1)[1].split()
                    seconds = (int(stat[11]) + int(stat[12])) / self._ticks
                    resident = max(0, int(stat[21])) * self._page_size
                    if resident == 0:
                        continue
                except (OSError, ValueError, IndexError):
                    continue
                previous = self._usage.get(pid)
                cpu = None
                if previous is not None and self._identity.get(pid) == stat[19]:
                    actual, _, _ = previous
                    if seconds >= actual and elapsed:
                        cpu = 100 * (seconds - actual) / elapsed
                identities[pid] = stat[19]
                usage[pid] = (seconds, cpu, resident)
                fqn, confidence = candidate
                candidates.setdefault(fqn, []).append((pid, confidence))
        resolved = {
            fqn: matches[0] for fqn, matches in candidates.items() if len(matches) == 1
        }
        samples: dict[str, tuple[ProcessCpuSample, ...]] = {}
        if elapsed is not None and 5 <= elapsed <= 7.5:
            for fqn, (pid, confidence) in resolved.items():
                cpu = usage[pid][1]
                if (
                    confidence >= 0.9
                    and self._nodes.get(fqn) == (pid, confidence)
                    and fqn not in self._uncertain
                    and cpu is not None
                ):
                    sample = ProcessCpuSample(interval_s=elapsed, cpu_percent=cpu)
                    samples[fqn] = (*self._cpu_samples.get(fqn, ())[-11:], sample)
        self._nodes = resolved
        self._usage = usage
        self._identity = identities
        self._cpu_samples = samples
        self._uncertain.clear()

    @staticmethod
    def _node_from_args(args: list[str]) -> tuple[str, float] | None:
        if not args or not args[0]:
            return None
        name = Path(args[0]).name
        namespace = ""
        confidence = 0.55
        for index, argument in enumerate(args[:-1]):
            if argument not in {"-r", "--remap"}:
                continue
            key, _, value = args[index + 1].partition(":=")
            if key in {"__node", "__name"} and value:
                name = value
                confidence = 0.9
            elif key == "__ns":
                namespace = value.strip("/")
        return f"/{namespace + '/' if namespace else ''}{name}", confidence
