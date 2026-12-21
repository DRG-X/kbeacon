"""Collect host metrics exposed by Linux procfs without changing the ROS graph."""

import math
import os
import re
import time
from collections.abc import Iterator
from pathlib import Path, PurePosixPath
from stat import S_ISDIR

from lens_core.models import HostInterfaceCounters, HostState

from lens_agent.thermal import ThermalReader

_INTERFACE = re.compile(r"[a-zA-Z0-9_.:@+-]{1,64}")
_COUNTER = re.compile(r"[0-9]{1,20}")
_CGROUP_ROOT = Path("/sys/fs/cgroup")
_MOUNT_DEVICE = re.compile(r"([0-9]{1,8}):([0-9]{1,8})")
_MOUNT_ESCAPE = re.compile(r"\\(?:040|011|012|134)")
_MOUNT_CHARACTERS = {r"\040": " ", r"\011": "\t", r"\012": "\n", r"\134": "\\"}


def _read(path: Path, *, first_line: bool = False, encoding: str = "ascii") -> str:
    try:
        errors = "surrogateescape" if encoding == "utf-8" else "strict"
        with path.open(encoding=encoding, errors=errors) as stream:
            if first_line:
                return stream.readline(1024)
            content = stream.read(64 * 1024 + 1)
    except (OSError, UnicodeError):
        return ""
    return content if len(content) <= 64 * 1024 else ""


def _absolute_cgroup_path(value: str) -> PurePosixPath | None:
    path = PurePosixPath(value)
    if (
        len(value) <= 4096
        and path.root == "/"
        and ".." not in path.parts
        and "\0" not in value
    ):
        return path
    return None


def _mount_path(value: str) -> PurePosixPath | None:
    return _absolute_cgroup_path(
        _MOUNT_ESCAPE.sub(lambda match: _MOUNT_CHARACTERS[match[0]], value)
    )


def _legacy_cpu_mounts(
    mountinfo: str, membership: PurePosixPath
) -> Iterator[tuple[PurePosixPath, PurePosixPath, tuple[int, int]]]:
    for row in mountinfo.split("\n"):
        mount, separator, filesystem = row.partition(" - ")
        fields = mount.split(" ")
        target = filesystem.split(" ")
        if (
            not separator
            or len(fields) < 6
            or len(target) != 3
            or target[0] != "cgroup"
            or "cpu" not in target[2].split(",")
            or (device := _MOUNT_DEVICE.fullmatch(fields[2])) is None
        ):
            continue
        root, point = _mount_path(fields[3]), _mount_path(fields[4])
        if root is not None and point is not None and membership.is_relative_to(root):
            yield root, point, (int(device[1]), int(device[2]))


class HostReader:
    def __init__(
        self,
        proc: Path = Path("/proc"),
        cgroup: Path = _CGROUP_ROOT,
        *,
        cpu_sysfs: Path = Path("/sys/devices/system/cpu"),
    ) -> None:
        self._proc = proc
        self._cgroup_root = cgroup
        self._thermal = ThermalReader(cpu_sysfs)
        self._previous_cpu: tuple[int, int] | None = None
        self._previous_throttling: (
            tuple[tuple[int, int, bool, int, int], int] | None
        ) = None

    def _read(self, name: str, *, first_line: bool = False) -> str:
        return _read(self._proc / name, first_line=first_line)

    def _cpu(self) -> float | None:
        fields = self._read("stat", first_line=True).split()
        previous = self._previous_cpu
        self._previous_cpu = None
        if len(fields) < 5 or fields[0] != "cpu":
            return None
        try:
            ticks = [int(field) for field in fields[1:9]]
        except ValueError:
            return None
        if min(ticks) < 0:
            return None
        # Guest ticks are already included in user and nice time.
        total = sum(ticks)
        idle = sum(ticks[3:5])
        self._previous_cpu = total, idle
        if previous is None:
            return None
        interval = total - previous[0]
        idle_interval = idle - previous[1]
        if interval <= 0 or not 0 <= idle_interval <= interval:
            return None
        return 100 * (interval - idle_interval) / interval

    def _memory(self) -> dict[str, int]:
        wanted = {"MemTotal", "MemAvailable", "SwapTotal", "SwapFree"}
        values: dict[str, int] = {}
        for line in self._read("meminfo").splitlines():
            name, _, value = line.partition(":")
            parts = value.split()
            if (
                name in wanted
                and len(parts) == 2
                and parts[1] == "kB"
                and _COUNTER.fullmatch(parts[0])
            ):
                values[name] = int(parts[0]) * 1024
        return values

    def _load(self) -> tuple[float, float, float] | None:
        try:
            one, five, fifteen = map(
                float, self._read("loadavg", first_line=True).split()[:3]
            )
        except ValueError:
            return None
        if all(math.isfinite(value) and value >= 0 for value in (one, five, fifteen)):
            return one, five, fifteen
        return None

    def _interfaces(self) -> list[HostInterfaceCounters]:
        interfaces: dict[str, HostInterfaceCounters] = {}
        for line in self._read("net/dev").splitlines():
            interface, separator, data = line.rpartition(":")
            name = interface.strip()
            fields = data.split()
            if separator and _INTERFACE.fullmatch(name) and len(fields) == 16:
                received, transmitted = fields[0], fields[8]
                if _COUNTER.fullmatch(received) and _COUNTER.fullmatch(transmitted):
                    interfaces[name] = HostInterfaceCounters(
                        name=name,
                        received_bytes=received,
                        transmitted_bytes=transmitted,
                    )
        return [interfaces[name] for name in sorted(interfaces)[:64]]

    def _legacy_directory(
        self, membership: PurePosixPath
    ) -> tuple[Path, os.stat_result] | None:
        mounts = _legacy_cpu_mounts(
            _read(self._proc / "self/mountinfo", encoding="utf-8"), membership
        )
        for root, mountpoint, device in sorted(
            mounts, key=lambda item: len(item[0].parts), reverse=True
        ):
            try:
                point = Path(mountpoint)
                if self._cgroup_root != _CGROUP_ROOT:
                    # Rebase a procfs fixture onto its injected cgroup root.
                    override = self._cgroup_root.resolve(strict=True)
                    if mountpoint.is_relative_to(_CGROUP_ROOT):
                        point = override / mountpoint.relative_to(_CGROUP_ROOT)
                    elif not point.is_relative_to(override):
                        continue
                directory = point / membership.relative_to(root)
                if directory.resolve(strict=True) != directory:
                    continue
                stat = directory.stat()
                if (
                    S_ISDIR(stat.st_mode)
                    and (os.major(stat.st_dev), os.minor(stat.st_dev)) == device
                ):
                    return directory, stat
            except (OSError, ValueError, RuntimeError):
                continue
        return None

    def _observer_cgroup(self) -> tuple[Path, os.stat_result, bool] | None:
        entries = [
            fields
            for line in _read(self._proc / "self/cgroup", encoding="utf-8").split("\n")
            if len(fields := line.split(":", 2)) == 3
        ]
        legacy = [entry for entry in entries if "cpu" in entry[1].split(",")]
        if legacy:
            if len(legacy) != 1:
                return None
            hierarchy, _, membership = legacy[0]
            if (
                not _COUNTER.fullmatch(hierarchy)
                or int(hierarchy) == 0
                or (path := _absolute_cgroup_path(membership)) is None
            ):
                return None
            visible = self._legacy_directory(path)
            return (*visible, True) if visible is not None else None

        unified = [
            path
            for hierarchy, controllers, path in entries
            if hierarchy == "0" and not controllers
        ]
        if len(unified) != 1 or len(unified[0]) > 1024:
            return None
        relative = _absolute_cgroup_path(unified[0])
        if relative is None:
            return None
        try:
            root = self._cgroup_root.resolve(strict=True)
            directory = root.joinpath(*relative.parts[1:]).resolve(strict=True)
            if not directory.is_relative_to(root):
                return None
            return directory, directory.stat(), False
        except (OSError, ValueError, RuntimeError):
            return None

    def _throttling(self) -> tuple[float | None, int | None]:
        previous = self._previous_throttling
        self._previous_throttling = None
        scope = self._observer_cgroup()
        if scope is None:
            return None, None
        directory, stat, legacy = scope
        values = (
            [
                _read(directory / name, first_line=True).strip()
                for name in ("cpu.cfs_quota_us", "cpu.cfs_period_us")
            ]
            if legacy
            else _read(directory / "cpu.max", first_line=True).split()
        )
        if len(values) != 2 or not all(_COUNTER.fullmatch(value) for value in values):
            return None, None
        quota, period = map(int, values)
        if quota == 0 or period == 0:
            return None, None
        counters = [
            parts[1]
            for line in _read(directory / "cpu.stat").splitlines()
            if len(parts := line.split()) == 2 and parts[0] == "nr_throttled"
        ]
        if len(counters) != 1 or not _COUNTER.fullmatch(counters[0]):
            return quota / period, None
        identity = stat.st_dev, stat.st_ino, legacy, quota, period
        count = int(counters[0])
        self._previous_throttling = identity, count
        delta = (
            count - previous[1]
            if previous is not None and previous[0] == identity
            else -1
        )
        return quota / period, delta if delta >= 0 else None

    def read(self) -> HostState:
        values = self._memory()
        total, available = values.get("MemTotal"), values.get("MemAvailable")
        swap_total, swap_free = values.get("SwapTotal"), values.get("SwapFree")
        quota, throttled = self._throttling()
        return HostState(
            cpu_percent=self._cpu(),
            memory_total_bytes=total or None,
            memory_bytes=total - available
            if total and available is not None and available <= total
            else None,
            swap_total_bytes=swap_total,
            swap_used_bytes=swap_total - swap_free
            if swap_total is not None
            and swap_free is not None
            and swap_free <= swap_total
            else None,
            load_average=self._load(),
            interfaces=self._interfaces(),
            observer_cpu_quota_cores=quota,
            observer_cpu_throttled_periods=throttled,
            thermal_throttled_cpus=self._thermal.read(time.monotonic()),
        )
