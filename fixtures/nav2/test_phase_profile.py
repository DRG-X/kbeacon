from types import SimpleNamespace

import phase_profile


def test_keeps_the_first_scan_demotion_and_only_the_largest_windows(monkeypatch):
    clock = [0, 0, 0]
    monkeypatch.setattr(
        phase_profile,
        "time",
        SimpleNamespace(
            monotonic_ns=lambda: clock[0],
            process_time_ns=lambda: clock[1],
            thread_time_ns=lambda: clock[2],
        ),
    )
    profile = phase_profile.PhaseProfile()
    profile.start(0, None)
    graph = profile.track("graph", lambda: clock.__setitem__(2, clock[2] + 1))

    for index in range(8):
        clock[:2] = [clock[0] + 1000, clock[1] + 10]
        if index == 1:
            profile.collection("start", {"generation": 2})
            clock[2] += 3
            profile.collection("stop", {"generation": 2})
        graph()
        profile.checkpoint(float(index), ["/scan"] if index else [])

    report = profile.report()
    assert report["first_scan_demotion"] == {
        "elapsed_ns": 2000,
        "window_ns": 1000,
        "cpu_percent": 1.0,
        "demoted_topics": ["/scan"],
        "other_threads_cpu_ns": 6,
        "gc_ns_by_generation": [0, 0, 3],
        "phase_cpu_ns": {"graph": 1},
    }
    assert [item["cpu_percent"] for item in report["peak_windows"]] == [7, 6, 5, 4, 3]
    assert report["phases"]["graph"] == {"thread_cpu_ns": 8, "calls": 8}
