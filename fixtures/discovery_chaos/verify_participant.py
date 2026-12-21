"""Corroborate Fast DDS modes in a disposable, loopback-only Jazzy container."""

import json
import os
import socket
import subprocess
import sys
import tempfile
from pathlib import Path

HOST = "127.0.0.1"


def start_participant() -> None:
    import rclpy

    rclpy.init(args=[])
    node = rclpy.create_node("lens_discovery_mode_control")
    try:
        print("ready", flush=True)
        sys.stdin.readline()
    finally:
        node.destroy_node()
        rclpy.shutdown()


def observe(mode: str, base: dict[str, str]) -> None:
    # Each ROS participant has one controlled destination in this network
    # namespace. A missing announcement is inconclusive and fails the test.
    with (
        tempfile.TemporaryDirectory() as root,
        socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as receiver,
    ):
        receiver.bind((HOST, 0))
        port = receiver.getsockname()[1]
        receiver.settimeout(10)
        launch = base.copy()
        if mode == "client":
            launch["ROS_DISCOVERY_SERVER"] = f"{HOST}:{port}"
        else:
            profile = Path(root) / "simple.xml"
            profile.write_text(
                f"""<profiles xmlns="http://www.eprosima.com/XMLSchemas/fastRTPS_Profiles">
<participant profile_name="lens_simple" is_default_profile="true">
  <rtps><builtin>
    <discovery_config><discoveryProtocol>SIMPLE</discoveryProtocol></discovery_config>
    <initialPeersList><locator><udpv4><address>{HOST}</address><port>{port}</port></udpv4></locator></initialPeersList>
  </builtin></rtps>
</participant></profiles>""",
                encoding="utf-8",
            )
            launch["FASTRTPS_DEFAULT_PROFILES_FILE"] = str(profile)
        with subprocess.Popen(
            [sys.executable, __file__, "participant"],
            env=launch,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
        ) as child:
            try:
                packet, sender = receiver.recvfrom(65535)
                assert sender[0] == HOST and packet.startswith(b"RTPS"), mode
                output, _ = child.communicate(b"stop\n", timeout=10)
                assert child.returncode == 0 and b"ready" in output.splitlines(), mode
            finally:
                if child.poll() is None:
                    child.kill()


def verify() -> None:
    base = dict(
        os.environ,
        ROS_DOMAIN_ID="15",
        ROS_AUTOMATIC_DISCOVERY_RANGE="SYSTEM_DEFAULT",
        RMW_IMPLEMENTATION="rmw_fastrtps_cpp",
    )
    for key in (
        "ROS_DISCOVERY_SERVER",
        "ROS_SUPER_CLIENT",
        "FASTRTPS_DEFAULT_PROFILES_FILE",
        "FASTDDS_DEFAULT_PROFILES_FILE",
        "ROS_LOCALHOST_ONLY",
        "ROS_STATIC_PEERS",
    ):
        base.pop(key, None)
    for mode in ("simple", "client"):
        observe(mode, base)
        for configured in (False, True):
            env = base.copy()
            if configured:
                env["ROS_DISCOVERY_SERVER"] = f"{HOST}:11811"
            result = subprocess.run(
                [
                    sys.executable,
                    "-m",
                    "lens_cli.main",
                    "doctor",
                    "--network",
                    "--participant-discovery",
                    mode,
                    "--json",
                    "--fail-on",
                    "warning",
                ],
                env=env,
                capture_output=True,
                text=True,
                timeout=15,
            )
            expected = configured != (mode == "client")
            assert result.returncode == int(expected), result.stderr
            assert HOST not in result.stdout
            report = json.loads(result.stdout)
            assert report["participant_discovery"] == mode
            rules = [finding["rule_id"] for finding in report["findings"]]
            assert rules == (["NET-008"] if expected else []), report
            print(
                f"Jazzy Fast DDS {mode} observed on loopback, server variable {configured}, findings {rules}",
                flush=True,
            )


if __name__ == "__main__":
    start_participant() if sys.argv[1:] == ["participant"] else verify()
