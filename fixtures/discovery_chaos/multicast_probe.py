"""Observe UDP delivery in private Docker namespaces without a ROS image."""

import json
import os
import secrets
import select
import subprocess
import sys
from pathlib import Path
from tempfile import TemporaryDirectory


def docker(*arguments: str, timeout: int = 12) -> str:
    return subprocess.check_output(
        ["docker", *arguments], text=True, timeout=timeout
    ).strip()


def pair(receiver: str, sender: str, rx: str, tx: str, unicast: str) -> dict:
    with subprocess.Popen(
        ["docker", "exec", receiver, "/probe", "rx", rx],
        stdout=subprocess.PIPE,
        text=True,
    ) as listener:
        assert listener.stdout is not None
        if not select.select([listener.stdout], [], [], 5)[0] or (
            listener.stdout.readline() != "ready\n"
        ):
            listener.terminate()
            raise RuntimeError("The multicast control listener did not become ready")
        docker("exec", sender, "/probe", "tx", tx, unicast)
        output, _ = listener.communicate(timeout=8)
        if listener.returncode != 0:
            raise RuntimeError("The multicast control listener failed")
        return json.loads(output)


def observe() -> dict:
    identifier = secrets.token_hex(5)
    tag = f"roslens-multicast-control:{identifier}"
    networks: list[str] = []
    containers: list[str] = []
    subnet = secrets.randbelow(250) + 1
    with TemporaryDirectory(prefix="roslens-multicast-control-") as temporary:
        stage = Path(temporary)
        subprocess.run(
            [
                "cc",
                "-Wall",
                "-Wextra",
                "-Werror",
                "-static",
                "-Os",
                "-s",
                str(Path(__file__).with_suffix(".c")),
                "-o",
                str(stage / "probe"),
            ],
            check=True,
            timeout=15,
        )
        (stage / "Dockerfile").write_text(
            'FROM scratch\nCOPY --chmod=0755 probe /probe\nENTRYPOINT ["/probe"]\n'
        )
        docker(
            "build", "--network=none", "--pull=false", "-t", tag, str(stage), timeout=30
        )

    def start(name: str, *network: str) -> str:
        container = docker(
            "run",
            "-d",
            "--rm",
            "--pull=never",
            "--name",
            f"roslens-mcast-{identifier}-{name}",
            "--read-only",
            "--cap-drop=ALL",
            "--security-opt=no-new-privileges",
            "--user",
            f"{os.getuid()}:{os.getgid()}",
            "--pids-limit",
            "24",
            *network,
            tag,
            "hold",
        )
        containers.append(container)
        return container

    try:
        local = start("loopback", "--network", "none")
        result = {
            "loopback": pair(local, local, "127.0.0.1", "127.0.0.1", "127.0.0.1"),
        }
        for network in (227, 228, 229):
            name = f"roslens-mcast-{identifier}-{network}"
            docker(
                "network",
                "create",
                "--internal",
                "--subnet",
                f"10.{network}.{subnet}.0/24",
                name,
            )
            networks.append(name)
        rx_ip, tx_ip = f"10.227.{subnet}.2", f"10.227.{subnet}.3"
        receiver = start("rx", "--network", networks[0], "--ip", rx_ip)
        sender = start("tx", "--network", networks[0], "--ip", tx_ip)
        result["shared_bridge"] = pair(receiver, sender, rx_ip, tx_ip, rx_ip)
        isolated_rx, isolated_tx = f"10.228.{subnet}.2", f"10.229.{subnet}.2"
        docker("network", "connect", "--ip", isolated_rx, networks[1], receiver)
        docker("network", "connect", "--ip", isolated_tx, networks[2], sender)
        result["isolated_multicast_interfaces"] = pair(
            receiver, sender, isolated_rx, isolated_tx, rx_ip
        )
        return {
            **result,
            "engine": docker("version", "--format", "{{.Server.Version}}"),
            "storage_driver": docker("info", "--format", "{{.Driver}}"),
            "image": docker("image", "inspect", tag, "--format", "{{.Id}}"),
        }
    finally:
        cleanup = (
            [("stop", "--time", "1", container) for container in containers]
            + [("network", "rm", network) for network in reversed(networks)]
            + [("image", "rm", tag)]
        )
        for command in cleanup:
            try:
                docker(*command)
            except (OSError, subprocess.SubprocessError):
                print(f"Could not clean up {command[-1]}", file=sys.stderr)


if __name__ == "__main__":
    evidence = observe()
    print(json.dumps(evidence, indent=2))
    if evidence["loopback"] != {"unicast": True, "multicast": True}:
        raise SystemExit("The loopback control did not receive both transfers")
