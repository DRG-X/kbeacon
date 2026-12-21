import importlib
from pathlib import Path
from types import SimpleNamespace

from lens_core.models import HostState
from test_host_pressure import findings


def test_perf_007_reports_thermal_throttling_from_cpu_counters():
    [finding] = findings(HostState(thermal_throttled_cpus=[2, 9]))
    assert finding.entities == ["host CPU"]
    assert finding.severity == "warning"
    assert finding.evidence[0].payload == {"logical_cpus": [2, 9]}
    assert not findings(HostState(thermal_throttled_cpus=[]))


def test_thermal_reader_baselines_each_counter_and_checks_at_bounded_intervals(
    tmp_path, monkeypatch
):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[2] / "lens-agent"))
    ThermalReader = importlib.import_module("lens_agent.thermal").ThermalReader
    reader = ThermalReader(tmp_path)

    def write(cpu, scope, count):
        folder = tmp_path / f"cpu{cpu}" / "thermal_throttle"
        folder.mkdir(parents=True, exist_ok=True)
        counter = folder / f"{scope}_throttle_count"
        counter.write_text(f"{count}\n")
        return counter

    core = write(2, "core", 1)
    write(2, "package", 3)
    second = write(9, "package", 3)
    write(11, "core", "malformed")
    assert reader.read(0) is None
    write(2, "core", 2)
    write(2, "package", 4)
    write(9, "package", 4)
    fresh = write(16, "core", 15)
    assert reader.read(1) is None
    assert reader.read(5) == [2, 9]
    assert reader.read(6) == [2, 9]
    core.write_text("0\n")
    second.unlink()
    assert reader.read(10) == []
    core.unlink()
    fresh.unlink()
    (tmp_path / "cpu2/thermal_throttle/package_throttle_count").unlink()
    assert reader.read(15) is None
    write(9, "package", 8)
    assert reader.read(20) is None
    assert reader.read(25) == []


def test_host_reader_supplies_thermal_evidence_to_the_rule(tmp_path, monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[2] / "lens-agent"))
    host = importlib.import_module("lens_agent.host")
    ticks = iter([20.0, 25.0, 30.0])
    monkeypatch.setattr(host, "time", SimpleNamespace(monotonic=lambda: next(ticks)))
    cpu = tmp_path / "sys/cpu1/thermal_throttle"
    cpu.mkdir(parents=True)
    counter = cpu / "core_throttle_count"
    counter.write_text("40\n")
    reader = host.HostReader(tmp_path / "proc", cpu_sysfs=tmp_path / "sys")
    assert reader.read().thermal_throttled_cpus is None
    counter.write_text("41\n")
    [finding] = findings(reader.read())
    assert finding.evidence[0].payload == {"logical_cpus": [1]}
    assert not findings(reader.read())
