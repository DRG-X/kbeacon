"""Local environment checks and one-session IPv4 discovery pairing."""

import argparse
import hashlib
import hmac
import ipaddress
import os
import re
import secrets
import selectors
import socket
import struct
import sys
import time
from contextlib import ExitStack
from pathlib import Path
from typing import get_args

from lens_core.diagnostics import WEIGHTS
from lens_core.rules.network import (
    DiscoveryEnvironment,
    DiscoveryPath,
    DiscoveryReport,
    ParticipantDiscovery,
    discovery_environment,
    discovery_report,
)
from pydantic import BaseModel, ConfigDict, Field

from lens_cli.connection import ConnectionFailure

_PAIR_PORT = 17774
_UDP_PORT = 17775
_MULTICAST_GROUP = "239.255.77.77"
_FRAME_LIMIT = 2048
_TAG_SIZE = 32
_WAIT_SECONDS = 30.0
_READ_SECONDS = 3.0
_PROBE_SECONDS = 1.5


class _Request(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    nonce: str = Field(pattern=r"^[a-f0-9]{32}$")
    environment: DiscoveryEnvironment


class _Ready(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    environment: DiscoveryEnvironment
    udp_port: int = Field(ge=1, le=65_535)


class _Sent(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    multicast: bool
    udp: bool


def _port(value: str) -> int:
    if not re.fullmatch(r"[0-9]{1,5}", value) or not 1 <= int(value) <= 65_535:
        raise argparse.ArgumentTypeError("expected a port from 1 to 65535")
    return int(value)


def _ipv4(value: str) -> str:
    try:
        return str(ipaddress.IPv4Address(value))
    except ipaddress.AddressValueError as exc:
        raise argparse.ArgumentTypeError("expected a local IPv4 address") from exc


def register_network(doctor: argparse.ArgumentParser) -> None:
    doctor.add_argument("--network", action="store_true", help="check ROS discovery")
    doctor.add_argument(
        "--participant-discovery",
        choices=get_args(ParticipantDiscovery),
        help="compare a confirmed local Fast DDS participant mode with the launch shell",
    )
    pair = doctor.add_mutually_exclusive_group()
    pair.add_argument(
        "--peer", metavar="HOST", help="pair with a Discovery Doctor listener"
    )
    pair.add_argument(
        "--listen", action="store_true", help="wait once for a paired Doctor"
    )
    doctor.add_argument(
        "--bind", type=_ipv4, help="listener address (default 127.0.0.1)"
    )
    doctor.add_argument(
        "--pair-port", type=_port, help=f"TCP pairing port (default {_PAIR_PORT})"
    )
    doctor.add_argument(
        "--udp-port", type=_port, help=f"listener UDP port (default {_UDP_PORT})"
    )
    doctor.add_argument(
        "--multicast-interface", type=_ipv4, help="local multicast interface IPv4"
    )
    doctor.add_argument(
        "--bridge", action="store_true", help="record a container bridge path"
    )


def validate_network(args: argparse.Namespace, parser: argparse.ArgumentParser) -> None:
    pair_options = (args.pair_port, args.multicast_interface, args.bridge)
    listen_options = (args.bind, args.udp_port)
    if args.participant_discovery and (
        not args.network
        or args.listen
        or args.peer
        or not discovery_environment(os.environ).fast_dds
    ):
        parser.error(
            "--participant-discovery requires a local --network check with RMW_IMPLEMENTATION set to Fast DDS"
        )
    if not args.network:
        if any((args.listen, args.peer, *pair_options, *listen_options)):
            parser.error("Discovery Doctor options require --network")
        return
    if (
        args.live
        or args.snapshot
        or args.bag
        or args.workspace
        or args.format not in {"text", "json"}
    ):
        parser.error(
            "Discovery Doctor uses the shell environment and text or JSON output"
        )
    if any(listen_options) and not args.listen:
        parser.error("--bind and --udp-port require --network --listen")
    if any(pair_options) and not (args.peer or args.listen):
        parser.error("pairing options require --listen or --peer")
    if args.listen and (args.pair_port or _PAIR_PORT) == (args.udp_port or _UDP_PORT):
        parser.error("Discovery Doctor requires separate multicast and UDP probe ports")


def _ephemeral_ports() -> tuple[int, int] | None:
    # Linux exposes the active network namespace's range through procfs.
    try:
        low, high = map(
            int, Path("/proc/sys/net/ipv4/ip_local_port_range").read_text().split()
        )
    except (OSError, ValueError):
        return None
    return (low, high) if 1 <= low <= high <= 65_535 else None


def _receive_exact(sock: socket.socket, size: int, deadline: float) -> bytes:
    received = bytearray()
    while len(received) < size:
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise TimeoutError
        sock.settimeout(remaining)
        data = sock.recv(size - len(received))
        if not data:
            raise ConnectionFailure("Discovery Doctor peer closed the pairing session")
        received.extend(data)
    return bytes(received)


def _tag(key: bytes, purpose: bytes, nonce: str, data: bytes = b"") -> bytes:
    return hmac.digest(
        key, b"ROSLens pairing v1\0" + purpose + nonce.encode() + data, hashlib.sha256
    )


def _send(
    sock: socket.socket, key: bytes, purpose: bytes, nonce: str, payload: BaseModel
) -> None:
    data = payload.model_dump_json().encode()
    sock.settimeout(_READ_SECONDS)
    sock.sendall(struct.pack("!H", len(data)) + _tag(key, purpose, nonce, data) + data)


def _receive(sock: socket.socket, key: bytes, purpose: bytes, nonce: str = "") -> bytes:
    deadline = time.monotonic() + _READ_SECONDS
    size = int.from_bytes(_receive_exact(sock, 2, deadline), "big")
    if not 0 < size <= _FRAME_LIMIT:
        raise ConnectionFailure("Discovery Doctor received an invalid frame size")
    signature = _receive_exact(sock, _TAG_SIZE, deadline)
    data = _receive_exact(sock, size, deadline)
    if not hmac.compare_digest(signature, _tag(key, purpose, nonce, data)):
        raise ConnectionFailure(
            "Discovery Doctor pairing code did not authenticate the peer"
        )
    return data


def _receiver(
    stack: ExitStack, address: str, port: int, *, multicast: bool = False
) -> socket.socket | None:
    try:
        with ExitStack() as pending:
            sock = pending.enter_context(
                socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            )
            if multicast:
                sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
                sock.bind(("", port))
                sock.setsockopt(
                    socket.IPPROTO_IP,
                    socket.IP_ADD_MEMBERSHIP,
                    socket.inet_aton(_MULTICAST_GROUP) + socket.inet_aton(address),
                )
                if sys.platform == "linux":
                    # Linux otherwise also delivers packets joined by another socket.
                    sock.setsockopt(socket.IPPROTO_IP, 49, 0)  # IP_MULTICAST_ALL
            else:
                sock.bind((address, port))
            sock.setblocking(False)
            stack.enter_context(pending.pop_all())
            return sock
    except OSError:
        return None


def _datagrams(
    address: str, destination: str, port: int, tag: bytes, *, multicast: bool = False
) -> bool:
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
            sock.settimeout(_PROBE_SECONDS)
            sock.bind((address, 0))
            if multicast:
                sock.setsockopt(
                    socket.IPPROTO_IP, socket.IP_MULTICAST_IF, socket.inet_aton(address)
                )
                sock.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_TTL, 1)
            for attempt in range(3):
                if attempt:
                    time.sleep(0.08)
                sock.sendto(tag, (destination, port))
        return True
    except OSError:
        return False


def _observe(
    probes: tuple[tuple[socket.socket | None, bytes], ...],
) -> list[bool | None]:
    results: list[bool | None] = []
    with selectors.DefaultSelector() as select:
        for index, (sock, tag) in enumerate(probes):
            results.append(False if sock else None)
            if sock:
                select.register(sock, selectors.EVENT_READ, (index, tag))
        deadline = time.monotonic() + _PROBE_SECONDS
        while select.get_map() and (remaining := deadline - time.monotonic()) > 0:
            for event, _ in select.select(remaining):
                index, tag = event.data
                sock, _ = probes[index]
                assert sock is not None
                try:
                    data = sock.recv(_TAG_SIZE + 1)
                except BlockingIOError:
                    continue
                if hmac.compare_digest(data, tag):
                    results[index] = True
                    select.unregister(sock)
    return results


def _listener(
    args: argparse.Namespace, environment: DiscoveryEnvironment, key: bytes
) -> DiscoveryReport:
    control_port, udp_port = args.pair_port or _PAIR_PORT, args.udp_port or _UDP_PORT
    bind = args.bind or "127.0.0.1"
    with ExitStack() as stack:
        listener = stack.enter_context(
            socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        )
        listener.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        listener.bind((bind, control_port))
        listener.listen(1)
        listener.settimeout(_WAIT_SECONDS)
        print(
            f"Pairing listener ready on {bind}:{control_port}",
            file=sys.stderr,
            flush=True,
        )
        control = stack.enter_context(listener.accept()[0])
        listener.close()
        request = _Request.model_validate_json(_receive(control, key, b"request"))
        local_ip = control.getsockname()[0]
        multicast = _receiver(
            stack, args.multicast_interface or local_ip, control_port, multicast=True
        )
        udp = _receiver(stack, local_ip, udp_port)
        _send(
            control,
            key,
            b"ready",
            request.nonce,
            _Ready(environment=environment, udp_port=udp_port),
        )
        sent = _Sent.model_validate_json(_receive(control, key, b"sent", request.nonce))
        multicast_received, udp_received = _observe(
            (
                (
                    multicast if sent.multicast else None,
                    _tag(key, b"multicast", request.nonce),
                ),
                (udp if sent.udp else None, _tag(key, b"udp", request.nonce)),
            )
        )
        path = DiscoveryPath(
            multicast_received=multicast_received,
            udp_received=udp_received,
            multicast_port=control_port,
            udp_port=udp_port,
            bridge=args.bridge,
        )
        _send(control, key, b"result", request.nonce, path)
    return discovery_report(environment, request.environment, path)


def _initiator(
    args: argparse.Namespace, environment: DiscoveryEnvironment, key: bytes
) -> DiscoveryReport:
    control_port = args.pair_port or _PAIR_PORT
    address = socket.gethostbyname(args.peer)
    target = ipaddress.IPv4Address(address)
    if target.is_unspecified or target.is_multicast or address == "255.255.255.255":
        raise ConnectionFailure("Discovery Doctor needs an individual IPv4 peer")
    request = _Request(nonce=secrets.token_hex(16), environment=environment)
    with socket.create_connection(
        (address, control_port), timeout=_READ_SECONDS
    ) as control:
        _send(control, key, b"request", "", request)
        ready = _Ready.model_validate_json(
            _receive(control, key, b"ready", request.nonce)
        )
        local_ip = control.getsockname()[0]
        sent = _Sent(
            multicast=_datagrams(
                args.multicast_interface or local_ip,
                _MULTICAST_GROUP,
                control_port,
                _tag(key, b"multicast", request.nonce),
                multicast=True,
            ),
            udp=_datagrams(
                local_ip, address, ready.udp_port, _tag(key, b"udp", request.nonce)
            ),
        )
        _send(control, key, b"sent", request.nonce, sent)
        path = DiscoveryPath.model_validate_json(
            _receive(control, key, b"result", request.nonce)
        )
    if args.bridge:
        path.bridge = True
    return discovery_report(environment, ready.environment, path)


def _show_report(report: DiscoveryReport) -> None:
    for label, env in (("Local", report.local), ("Peer", report.peer)):
        if env:
            domain = env.domain_id if env.domain_id is not None else "invalid"
            print(
                f"{label} · ROS {env.ros_distro or 'unreported'} · domain {domain} · "
                f"RMW {env.rmw or 'unreported'}"
            )
            print(
                f"  Discovery {env.discovery_range or 'default'} · "
                f"legacy localhost {'enabled' if env.localhost_only else 'unset'} · "
                f"static peers {env.static_peer_count} · "
                f"discovery server {'set' if env.discovery_server_configured else 'unset'}"
            )
    if report.participant_discovery:
        print(f"  Reported Fast DDS discovery mode · {report.participant_discovery}")
    if path := report.path:
        for label, received, port in (
            ("Multicast", path.multicast_received, path.multicast_port),
            ("UDP", path.udp_received, path.udp_port),
        ):
            status = {True: "received", False: "missing", None: "unavailable"}[received]
            print(f"{label} port {port} · {status} at listener")
    for finding in report.findings:
        print(
            f"[{finding.severity.upper()}] {finding.rule_id} {finding.summary} {finding.check}"
        )


def network_command(args: argparse.Namespace) -> int:
    environment = discovery_environment(os.environ, ephemeral_ports=_ephemeral_ports())
    code = os.environ.get("ROSLENS_PAIR_CODE")
    if args.listen and not code:
        code = secrets.token_hex(16)
        print(f"One-session pairing code: {code}", file=sys.stderr, flush=True)
    if args.listen or args.peer:
        if not code or not re.fullmatch(r"[a-fA-F0-9]{32}", code):
            raise ConnectionFailure(
                "Set ROSLENS_PAIR_CODE to the listener's 32-digit hex code"
            )
        key = bytes.fromhex(code)
        try:
            report = (
                _listener(args, environment, key)
                if args.listen
                else _initiator(args, environment, key)
            )
        except TimeoutError as exc:
            raise ConnectionFailure("Discovery Doctor pairing timed out") from exc
        except OSError as exc:
            raise ConnectionFailure(
                f"Discovery Doctor pairing could not open the paired path: {exc}"
            ) from exc
    else:
        report = discovery_report(
            environment, participant_discovery=args.participant_discovery
        )
    if args.json or args.format == "json":
        print(report.model_dump_json(indent=2))
    else:
        _show_report(report)
    return int(
        args.fail_on != "never"
        and any(
            WEIGHTS[item.severity] >= WEIGHTS[args.fail_on] for item in report.findings
        )
    )
