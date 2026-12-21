"""Confirm a paired NET-010 finding in an isolated live DDS domain."""

import json
import subprocess
import sys
from uuid import uuid4

from lens_core.rules.network import (
    DiscoveryReport,
    discovery_environment,
    discovery_report,
)

DOMAIN_ID = 16
RMW = "rmw_cyclonedds_cpp"
TOPIC = "/roslens_net010/chatter"
ENV_PREFIX = "ROSLENS_PEER_ENV "
ENV_FIELDS = ("ROS_DISTRO", "RMW_IMPLEMENTATION", "ROS_DOMAIN_ID")
REPORT_ENV = (
    f'printf "{ENV_PREFIX}%s %s %s\\n" '
    '"$ROS_DISTRO" "$RMW_IMPLEMENTATION" "$ROS_DOMAIN_ID"; '
)


def docker(*args: str) -> str:
    result = subprocess.run(
        ["docker", *args], text=True, capture_output=True, check=False, timeout=45
    )
    if result.returncode:
        print(result.stdout + result.stderr, file=sys.stderr, end="")
        result.check_returncode()
    return result.stdout


def observe_pair(network: str, talker_distro: str) -> DiscoveryReport:
    options = (
        "--pull",
        "never",
        "--network",
        network,
        "--read-only",
        "--tmpfs",
        "/tmp",
        "--env",
        "ROS_HOME=/tmp/ros",
        "--env",
        f"ROS_DOMAIN_ID={DOMAIN_ID}",
        "--env",
        f"RMW_IMPLEMENTATION={RMW}",
    )
    talker = docker(
        "run",
        "--detach",
        *options,
        f"roslens-m0-{talker_distro}:test",
        "bash",
        "-ec",
        REPORT_ENV + 'exec ros2 run demo_nodes_cpp talker --ros-args -r chatter:="$1"',
        "talker",
        TOPIC,
    ).strip()
    try:
        listener = docker(
            "run",
            "--rm",
            *options,
            "roslens-m0-jazzy:test",
            "bash",
            "-ec",
            REPORT_ENV
            + 'exec timeout --kill-after=2s 20s ros2 topic echo "$1" std_msgs/msg/String --once',
            "listener",
            TOPIC,
        )
        assert any(
            line.startswith("data: 'Hello World:") for line in listener.splitlines()
        ), listener
        environments = []
        for output, distro in (
            (listener, "jazzy"),
            (docker("logs", talker), talker_distro),
        ):
            [line] = [
                line.removeprefix(ENV_PREFIX)
                for line in output.splitlines()
                if line.startswith(ENV_PREFIX)
            ]
            values = line.split()
            assert values == [distro, RMW, str(DOMAIN_ID)], line
            environments.append(
                discovery_environment(dict(zip(ENV_FIELDS, values, strict=True)))
            )
        local, peer = environments
        return discovery_report(local, peer)
    except subprocess.CalledProcessError:
        print(docker("logs", "--tail", "20", talker), file=sys.stderr, end="")
        raise
    finally:
        docker("rm", "--force", talker)


def main() -> None:
    name = f"roslens-net010-{uuid4().hex[:12]}"
    network = docker("network", "create", "--internal", name).strip()
    try:
        for distro, expected in (("jazzy", []), ("humble", ["NET-010"])):
            report = observe_pair(network, distro)
            assert [item.rule_id for item in report.findings] == expected, report
            if expected:
                assert report.findings[0].evidence == {
                    "domain_id": DOMAIN_ID,
                    "local_distro": "jazzy",
                    "peer_distro": "humble",
                }, report
            print(
                json.dumps(
                    {"topic": TOPIC, "received": True, **report.model_dump(mode="json")}
                ),
                flush=True,
            )
    finally:
        docker("network", "rm", network)


if __name__ == "__main__":
    main()
