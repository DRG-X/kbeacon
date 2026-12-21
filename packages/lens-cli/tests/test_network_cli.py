"""Exercise the real Discovery Doctor command and its paired socket handshake."""

import json
import os
import selectors
import socket
import subprocess
import sys
from collections.abc import Iterator
from contextlib import contextmanager

import pytest
from lens_cli.main import main

_COMMAND = [sys.executable, "-m", "lens_cli.main", "doctor", "--network", "--json"]
_PAIR_CODE = "123456789abcdef0123456789abcdef0"


@contextmanager
def _listen() -> Iterator[tuple[subprocess.Popen[str], int, dict[str, str]]]:
    with (
        socket.socket(socket.AF_INET, socket.SOCK_STREAM) as tcp,
        socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as udp,
    ):
        tcp.bind(("127.0.0.1", 0))
        udp.bind(("127.0.0.1", 0))
        control_port = tcp.getsockname()[1]
        udp_port = udp.getsockname()[1]
    env = {
        **os.environ,
        "ROSLENS_PAIR_CODE": _PAIR_CODE,
        "ROS_DOMAIN_ID": "32",
        "ROS_DISTRO": "jazzy",
        "RMW_IMPLEMENTATION": "rmw_cyclonedds_cpp",
        "ROS_AUTOMATIC_DISCOVERY_RANGE": "SUBNET",
        "ROS_LOCALHOST_ONLY": "0",
        "ROS_STATIC_PEERS": "",
        "ROS_DISCOVERY_SERVER": "",
    }
    with subprocess.Popen(
        [
            *_COMMAND,
            "--listen",
            "--pair-port",
            str(control_port),
            "--udp-port",
            str(udp_port),
        ],
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    ) as process:
        try:
            assert process.stderr is not None
            with selectors.DefaultSelector() as ready:
                ready.register(process.stderr, selectors.EVENT_READ)
                assert ready.select(timeout=8), (
                    "Discovery Doctor listener startup timed out"
                )
                assert "Pairing listener ready" in process.stderr.readline()
            yield process, control_port, env
        finally:
            if process.poll() is None:
                process.kill()


def test_local_configuration_and_option_validation(monkeypatch, capsys) -> None:
    monkeypatch.setenv("ROS_DOMAIN_ID", "310")
    assert main(["doctor", "--network", "--json", "--fail-on", "warning"]) == 1
    report = json.loads(capsys.readouterr().out)
    assert report["peer"] is None
    assert report["path"] is None
    assert "NET-001" in {item["rule_id"] for item in report["findings"]}
    for args in (
        ["--peer", "127.0.0.1"],
        ["--network", "--live"],
        ["--network", "--bind", "0.0.0.0"],
        ["--network", "--format", "html"],
    ):
        with pytest.raises(SystemExit) as failure:
            main(["doctor", *args])
        assert failure.value.code == 2


@pytest.mark.skipif(sys.platform != "linux", reason="Linux loopback multicast check")
def test_paired_udp_and_multicast_with_different_domains() -> None:
    with _listen() as (listener, control_port, env):
        initiator = subprocess.run(
            [*_COMMAND, "--pair-port", str(control_port), "--peer", "127.0.0.1"],
            env={**env, "ROS_DOMAIN_ID": "33"},
            text=True,
            capture_output=True,
            timeout=8,
            check=True,
        )
        listener_json, stderr = listener.communicate(timeout=5)
        assert listener.returncode == 0, stderr
    peer = json.loads(initiator.stdout)
    local = json.loads(listener_json)
    assert peer["path"]["multicast_received"] is True
    assert peer["path"]["udp_received"] is True
    assert peer["path"] == local["path"]
    assert peer["peer"] == local["local"]
    assert [item["rule_id"] for item in peer["findings"]] == ["NET-001"]


def test_pairing_with_wrong_code_releases_listener() -> None:
    with _listen() as (listener, control_port, env):
        initiator = subprocess.run(
            [*_COMMAND, "--pair-port", str(control_port), "--peer", "127.0.0.1"],
            env={**env, "ROSLENS_PAIR_CODE": "0" * 32},
            text=True,
            capture_output=True,
            timeout=8,
            check=False,
        )
        listener_json, stderr = listener.communicate(timeout=5)
        assert listener.returncode == initiator.returncode == 3
    assert not listener_json and not initiator.stdout
    assert "did not authenticate the peer" in stderr


def test_participant_mode_is_explicit_local_and_address_free(monkeypatch, capsys):
    monkeypatch.setenv("RMW_IMPLEMENTATION", "rmw_fastrtps_cpp")
    monkeypatch.setenv("ROS_DISCOVERY_SERVER", "local.example:11811")
    monkeypatch.setenv("ROS_DOMAIN_ID", "15")
    base = ["doctor", "--network", "--json", "--fail-on", "warning"]
    assert main([*base, "--participant-discovery", "simple"]) == 1
    output = capsys.readouterr().out
    assert "local.example" not in output
    assert json.loads(output)["findings"][0]["rule_id"] == "NET-008"
    assert main([*base, "--participant-discovery", "client"]) == 0
    assert json.loads(capsys.readouterr().out)["participant_discovery"] == "client"
    for flags in ([], ["--network", "--listen"], ["--network", "--peer", "127.0.0.1"]):
        with pytest.raises(SystemExit) as exc:
            main(["doctor", *flags, "--participant-discovery", "client"])
        assert exc.value.code == 2
    monkeypatch.setenv("RMW_IMPLEMENTATION", "rmw_cyclonedds_cpp")
    with pytest.raises(SystemExit) as exc:
        main([*base, "--participant-discovery", "client"])
    assert exc.value.code == 2
