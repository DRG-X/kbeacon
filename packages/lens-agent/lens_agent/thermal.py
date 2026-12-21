"""Read Linux thermal throttle counters where the CPU driver exposes them."""

import re
from pathlib import Path

_CPU = re.compile(r"cpu([0-9]{1,5})")
_COUNT = re.compile(r"[0-9]{1,20}")
_COUNTERS = ("core_throttle_count", "package_throttle_count")
_POLL_SECONDS = 5


class ThermalReader:
    def __init__(self, root: Path) -> None:
        self._root = root
        self._previous: dict[tuple[int, str], int] = {}
        self._result: list[int] | None = None
        self._next_poll = 0.0

    def _counters(self) -> dict[tuple[int, str], int]:
        values: dict[tuple[int, str], int] = {}
        try:
            cpus = list(self._root.iterdir())
        except OSError:
            return values
        for cpu in cpus:
            match = _CPU.fullmatch(cpu.name)
            if match is None:
                continue
            folder = cpu / "thermal_throttle"
            try:
                if not folder.is_dir():
                    continue
            except OSError:
                continue
            for name in _COUNTERS:
                try:
                    with (folder / name).open(encoding="ascii") as stream:
                        value = stream.read(22).strip()
                except (OSError, UnicodeError):
                    continue
                if _COUNT.fullmatch(value):
                    values[int(match[1]), name] = int(value)
        return values

    def read(self, now: float) -> list[int] | None:
        if now >= self._next_poll:
            self._next_poll = now + _POLL_SECONDS
            current = self._counters()
            comparable = {
                key: value - self._previous[key]
                for key, value in current.items()
                if key in self._previous and value >= self._previous[key]
            }
            self._previous = current
            # Package counters can be replicated on sibling CPUs. Report the
            # affected logical CPUs once each instead of summing event counts.
            self._result = (
                sorted({cpu for (cpu, _), delta in comparable.items() if delta > 0})
                if comparable
                else None
            )
        return self._result
