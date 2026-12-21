"""Verify expected Discovery Doctor evidence in each isolated scenario."""

import json
import os
import sys
from pathlib import Path

EXPECTED = {
    "healthy": set(),
    "domain": {"NET-001"},
    "middleware": {"NET-002"},
    "localhost": {"NET-003"},
    "bridge": {"NET-009"},
    "udp": {"NET-005"},
}


def main(scenario: str, result_path: Path, control_path: Path) -> None:
    report = json.loads(result_path.read_bytes())
    path = report["path"]
    multicast = path["multicast_received"]
    udp = path["udp_received"]
    expected = EXPECTED[scenario]
    if multicast is False:
        expected = expected | {"NET-004"}
    rules = {item["rule_id"] for item in report["findings"]}
    assert rules == expected, (scenario, sorted(rules), sorted(expected), path)
    assert multicast in {True, False}, path
    assert udp is (scenario != "udp"), path
    assert path["udp_port"] == 11160
    if scenario == "bridge":
        assert multicast is False, path
    else:
        control = json.loads(control_path.read_bytes())
        assert multicast is control["path"]["multicast_received"], path
    print(
        json.dumps(
            {
                "scenario": scenario,
                "rules": sorted(rules),
                "multicast_received": multicast,
                "udp_received": udp,
            }
        ),
        flush=True,
    )
    if scenario == "healthy" and multicast is False:
        if os.environ.get("ROSLENS_DISCOVERY_REQUIRE_ALL") == "1":
            raise SystemExit(
                "Same-bridge multicast is required for discovery acceptance."
            )
        print(
            "Same-bridge multicast did not reach the control listener. "
            "Isolated-bridge causality remains pending.",
            file=sys.stderr,
            flush=True,
        )


if __name__ == "__main__":
    main(sys.argv[1], Path(sys.argv[2]), Path(sys.argv[3]))
