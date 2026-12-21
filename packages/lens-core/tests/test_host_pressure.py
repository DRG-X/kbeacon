import importlib
import os
from datetime import datetime, timezone
from pathlib import Path

import pytest
from lens_core.models import HostState, Snapshot
from lens_core.rules import evaluate_snapshot


def findings(host: HostState):
    snapshot = Snapshot(
        source_id="host-fixture",
        ts=datetime(2026, 1, 1, tzinfo=timezone.utc),
        ros_distro="jazzy",
        rmw="rmw_cyclonedds_cpp",
        domain_id=0,
        host=host,
    )
    return [
        finding
        for finding in evaluate_snapshot(snapshot)
        if finding.rule_id == "PERF-007"
    ]


def test_uses_observed_memory_pressure_and_swap_independently():
    [memory] = findings(HostState(memory_bytes=91, memory_total_bytes=100))
    assert memory.evidence[0].payload["memory_percent"] == 91
    [swap] = findings(HostState(swap_used_bytes=1, swap_total_bytes=10))
    assert "swap in use" in swap.summary
    assert not findings(HostState(memory_bytes=90, memory_total_bytes=100))
    assert not findings(HostState(memory_bytes=94, swap_used_bytes=1))
    assert not findings(HostState(memory_bytes=101, memory_total_bytes=100))


def test_host_reader_keeps_cpu_deltas_and_exact_interface_counters(
    tmp_path, monkeypatch
):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[2] / "lens-agent"))
    HostReader = importlib.import_module("lens_agent.host").HostReader
    (tmp_path / "net").mkdir()
    (tmp_path / "loadavg").write_text("0.1 0.2 0.3 1/10 7\n")
    (tmp_path / "meminfo").write_text(
        "MemTotal: 1000 kB\nMemAvailable: 50 kB\nSwapTotal: 500 kB\nSwapFree: 490 kB\n"
    )
    (tmp_path / "net/dev").write_text(
        "lo: 9007199254740993 1 0 0 0 0 0 0 20 1 0 0 0 0 0 0\n"
    )
    stat = tmp_path / "stat"
    stat.write_text("cpu 10 0 10 80 0 0 0 0 8 0\n")
    reader = HostReader(tmp_path)
    assert reader.read().cpu_percent is None
    stat.write_text("cpu 30 0 10 160 0 0 0 0 20 0\n")
    observed = reader.read()
    assert observed.cpu_percent == 20
    assert (
        observed.memory_bytes == 950 * 1024
        and observed.memory_total_bytes == 1000 * 1024
    )
    assert (
        observed.swap_used_bytes == 10 * 1024
        and observed.swap_total_bytes == 500 * 1024
    )
    assert observed.load_average == (0.1, 0.2, 0.3)
    assert observed.interfaces[0].received_bytes == "9007199254740993"
    stat.write_text("cpu 10 0 10 80 0 0 0 0 8 0\n")
    assert reader.read().cpu_percent is None
    (tmp_path / "meminfo").unlink()
    missing = reader.read()
    assert missing.memory_bytes is None and missing.memory_total_bytes is None
    assert not findings(missing)


def test_observer_quota_requires_the_same_finite_cgroup_and_increasing_counter(
    tmp_path, monkeypatch
):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[2] / "lens-agent"))
    HostReader = importlib.import_module("lens_agent.host").HostReader
    proc = tmp_path / "proc"
    (proc / "self").mkdir(parents=True)
    (proc / "self/cgroup").write_text("0::/private\n")
    root = tmp_path / "sys"
    scope = root / "private"
    scope.mkdir(parents=True)
    (scope / "cpu.max").write_text("50000 100000\n")
    counters = scope / "cpu.stat"
    counters.write_text("nr_periods 100\nnr_throttled 2\n")
    reader = HostReader(proc, root)
    initial = reader.read()
    assert initial.observer_cpu_quota_cores == 0.5
    assert initial.observer_cpu_throttled_periods is None
    assert not findings(initial)
    counters.write_text("nr_periods 105\nnr_throttled 5\n")
    [throttled] = findings(reader.read())
    assert throttled.entities == ["observer cgroup"]
    assert throttled.evidence[0].payload == {
        "cpu_quota_cores": 0.5,
        "throttled_periods": 3,
        "scope": "observer cgroup",
    }
    assert not findings(reader.read())
    counters.write_text("nr_periods 1\nnr_throttled 0\n")
    assert reader.read().observer_cpu_throttled_periods is None
    (scope / "cpu.max").write_text("max 100000\n")
    assert not findings(reader.read())
    (proc / "self/cgroup").write_text("0::/../private\n")
    assert reader.read().observer_cpu_quota_cores is None


def _v1_cpu_fixture(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    *,
    mount_root: str = "/",
    mount_name: str = "cpu,cpuacct",
    membership: str = "/agents/reader",
    controller: str = "cpu,cpuacct",
):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[2] / "lens-agent"))
    HostReader = importlib.import_module("lens_agent.host").HostReader
    proc = tmp_path / "proc"
    (proc / "self").mkdir(parents=True)
    (proc / "self/cgroup").write_text(f"4:{controller}:{membership}\n")
    root = tmp_path / "sys"
    relative = Path(membership).relative_to(mount_root)
    scope = root / mount_name / relative
    scope.mkdir(parents=True)
    device = scope.stat().st_dev
    root_field = mount_root.replace(" ", r"\040")
    mount_field = mount_name.replace(" ", r"\040")
    (proc / "self/mountinfo").write_text(
        f"38 23 {os.major(device)}:{os.minor(device)} {root_field} "
        f"/sys/fs/cgroup/{mount_field} rw,nosuid shared:9 - cgroup cgroup rw,{controller}\n"
    )
    (scope / "cpu.cfs_quota_us").write_text("50000\n")
    (scope / "cpu.cfs_period_us").write_text("100000\n")
    (scope / "cpu.stat").write_text(
        "nr_periods 100\nnr_throttled 2\nthrottled_time 123\n"
    )
    return HostReader(proc, root), proc, scope


@pytest.mark.parametrize(
    ("mount_root", "mount_name", "membership", "controller"),
    [
        ("/", "cpu", "/agents/reader", "cpu"),
        (
            "/agents/shared pool",
            "cpu combined",
            "/agents/shared pool/reader:7",
            "cpu,cpuacct",
        ),
        ("/", "cpu", "/", "cpu"),
    ],
)
def test_v1_cpu_uses_the_visible_mount_root_and_counter(
    tmp_path, monkeypatch, mount_root, mount_name, membership, controller
):
    reader, _, scope = _v1_cpu_fixture(
        tmp_path,
        monkeypatch,
        mount_root=mount_root,
        mount_name=mount_name,
        membership=membership,
        controller=controller,
    )
    initial = reader.read()
    assert initial.observer_cpu_quota_cores == 0.5
    assert initial.observer_cpu_throttled_periods is None
    assert not findings(initial)

    (scope / "cpu.stat").write_text(
        "nr_periods 107\nnr_throttled 5\nthrottled_time 12345678\n"
    )
    [finding] = findings(reader.read())
    assert finding.evidence[0].payload == {
        "cpu_quota_cores": 0.5,
        "throttled_periods": 3,
        "scope": "observer cgroup",
    }
    assert reader.read().observer_cpu_throttled_periods == 0


def test_v1_cpu_uses_cpu_controller_on_hybrid_hosts_and_resets_when_evidence_changes(
    tmp_path, monkeypatch
):
    reader, proc, scope = _v1_cpu_fixture(tmp_path, monkeypatch, controller="cpu")
    membership = proc / "self/cgroup"
    membership.write_text("0::/unified\n5:cpuacct:/separate\n" + membership.read_text())
    unified = tmp_path / "sys/unified"
    unified.mkdir()
    (unified / "cpu.max").write_text("400000 100000\n")
    (unified / "cpu.stat").write_text("nr_throttled 99\n")
    assert reader.read().observer_cpu_quota_cores == 0.5

    quota = scope / "cpu.cfs_quota_us"
    counters = scope / "cpu.stat"
    quota.write_text("200000\n")
    counters.write_text("nr_throttled 8\n")
    changed = reader.read()
    assert changed.observer_cpu_quota_cores == 2
    assert changed.observer_cpu_throttled_periods is None
    counters.write_text("nr_throttled 9\n")
    assert reader.read().observer_cpu_throttled_periods == 1

    quota.write_text("-1\n")
    assert reader.read().observer_cpu_quota_cores is None
    quota.write_text("200000\n")
    counters.write_text("nr_throttled 11\n")
    assert reader.read().observer_cpu_throttled_periods is None
    counters.write_text("nr_throttled 0\n")
    assert reader.read().observer_cpu_throttled_periods is None


@pytest.mark.parametrize(
    "case",
    [
        "cpuacct",
        "outside_mount",
        "ancestor",
        "unsafe_path",
        "duplicate",
        "wrong_device",
    ],
)
def test_v1_cpu_abstains_when_it_cannot_prove_the_visible_scope(
    tmp_path, monkeypatch, case
):
    reader, proc, _ = _v1_cpu_fixture(tmp_path, monkeypatch)
    mountinfo = proc / "self/mountinfo"
    contents = mountinfo.read_text()
    membership = proc / "self/cgroup"
    if case == "cpuacct":
        mountinfo.write_text(contents.replace("rw,cpu,cpuacct", "rw,cpuacct"))
    elif case == "outside_mount":
        mountinfo.write_text(contents.replace(" / /sys", " /other /sys"))
    elif case == "ancestor":
        mountinfo.write_text(contents.replace(" / /sys", " /.. /sys"))
    elif case == "unsafe_path":
        membership.write_text("5:cpu:/agents/../reader\n")
    elif case == "duplicate":
        membership.write_text(membership.read_text() + "5:cpu:/agents/reader\n")
    else:
        mountinfo.write_text("38 23 4096:999 /" + contents.split(" /", 1)[1])
    observed = reader.read()
    assert observed.observer_cpu_quota_cores is None
    assert observed.observer_cpu_throttled_periods is None
    assert not findings(observed)
