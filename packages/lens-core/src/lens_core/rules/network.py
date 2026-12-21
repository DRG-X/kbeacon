"""Discovery Doctor findings from environment and paired path observations."""

import re
from collections.abc import Mapping
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, JsonValue, field_validator

from lens_core.models import Severity

ParticipantDiscovery = Literal["simple", "client", "super_client"]
DiscoveryRange = Literal["SUBNET", "LOCALHOST", "OFF", "SYSTEM_DEFAULT", "invalid"]
_SAFE_NAME = r"^[a-z0-9_]+$"
_FAST_DDS = {"rmw_fastrtps_cpp", "rmw_fastrtps_dynamic_cpp"}


class DiscoveryEnvironment(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    ros_distro: str | None = Field(default=None, pattern=_SAFE_NAME, max_length=64)
    rmw: str | None = Field(default=None, pattern=_SAFE_NAME, max_length=64)
    domain_id: int | None = Field(default=0, ge=0, le=999_999_999)
    localhost_only: bool = False
    discovery_range: DiscoveryRange | None = None
    static_peer_count: int = Field(default=0, ge=0, le=65_536)
    discovery_server_configured: bool = False
    ephemeral_ports: tuple[int, int] | None = None

    @property
    def fast_dds(self) -> bool:
        return self.rmw in _FAST_DDS

    @field_validator("ephemeral_ports")
    @classmethod
    def _port_range(cls, ports: tuple[int, int] | None) -> tuple[int, int] | None:
        if ports is not None and not 1 <= ports[0] <= ports[1] <= 65_535:
            raise ValueError("invalid ephemeral port range")
        return ports


class DiscoveryPath(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    multicast_received: bool | None = None
    udp_received: bool | None = None
    multicast_port: int = Field(ge=1, le=65_535)
    udp_port: int = Field(ge=1, le=65_535)
    bridge: bool = False


class DiscoveryFinding(BaseModel):
    rule_id: str
    severity: Severity
    summary: str
    evidence: dict[str, JsonValue]
    check: str


class DiscoveryReport(BaseModel):
    local: DiscoveryEnvironment
    peer: DiscoveryEnvironment | None = None
    path: DiscoveryPath | None = None
    findings: list[DiscoveryFinding]
    participant_discovery: ParticipantDiscovery | None = None


def discovery_environment(
    env: Mapping[str, str], *, ephemeral_ports: tuple[int, int] | None = None
) -> DiscoveryEnvironment:
    """Read an allowlist. Peer addresses and discovery-server values stay local."""
    domain = env.get("ROS_DOMAIN_ID", "").strip()
    domain_id = 0 if not domain else None
    if re.fullmatch(r"[0-9]{1,9}", domain):
        domain_id = int(domain)
    discovery = env.get("ROS_AUTOMATIC_DISCOVERY_RANGE", "")
    ranges: dict[str, DiscoveryRange] = {
        "SUBNET": "SUBNET",
        "LOCALHOST": "LOCALHOST",
        "OFF": "OFF",
        "SYSTEM_DEFAULT": "SYSTEM_DEFAULT",
    }
    return DiscoveryEnvironment(
        ros_distro=_safe_name(env.get("ROS_DISTRO")),
        rmw=_safe_name(env.get("RMW_IMPLEMENTATION")),
        domain_id=domain_id,
        localhost_only=env.get("ROS_LOCALHOST_ONLY") == "1",
        discovery_range=ranges.get(discovery, "invalid") if discovery else None,
        static_peer_count=min(
            sum(
                bool(peer.strip())
                for peer in env.get("ROS_STATIC_PEERS", "").split(";")
            ),
            65_536,
        ),
        discovery_server_configured=bool(env.get("ROS_DISCOVERY_SERVER", "").strip()),
        ephemeral_ports=ephemeral_ports,
    )


def _safe_name(value: str | None) -> str | None:
    if value and len(value) <= 64 and re.fullmatch(_SAFE_NAME, value):
        return value
    return None


def _domain_findings(
    local: DiscoveryEnvironment, peer: DiscoveryEnvironment | None
) -> list[DiscoveryFinding]:
    findings = []
    for source, env in (("local", local), ("peer", peer)):
        if env is None:
            continue
        domain = env.domain_id
        if domain is None or domain > 232:
            findings.append(
                DiscoveryFinding(
                    rule_id="NET-001",
                    severity="warning",
                    summary=f"The {source} ROS domain is outside the default DDS range.",
                    evidence={"source": source, "domain_id": domain, "range": [0, 232]},
                    check="Choose an integer domain supported by the paired hosts.",
                )
            )
            continue
        # The default RTPS mapping for multicast plus its first unicast participant.
        base = 7400 + 250 * domain
        ports = [base, base + 1, base + 10, base + 11]
        if (
            env.rmw != "rmw_zenoh_cpp"
            and env.ephemeral_ports
            and any(
                env.ephemeral_ports[0] <= port <= env.ephemeral_ports[1]
                for port in ports
            )
        ):
            findings.append(
                DiscoveryFinding(
                    rule_id="NET-001",
                    severity="warning",
                    summary=f"The {source} domain's default RTPS ports overlap ephemeral ports.",
                    evidence={
                        "source": source,
                        "domain_id": domain,
                        "ports": ports,
                        "ephemeral_ports": list(env.ephemeral_ports),
                    },
                    check="Choose a domain away from the platform's ephemeral port range.",
                )
            )
    if (
        peer
        and None not in (local.domain_id, peer.domain_id)
        and local.domain_id != peer.domain_id
    ):
        findings.append(
            DiscoveryFinding(
                rule_id="NET-001",
                severity="warning",
                summary="The paired environments use different ROS domain IDs.",
                evidence={
                    "local_domain_id": local.domain_id,
                    "peer_domain_id": peer.domain_id,
                },
                check="Use the same domain ID when these environments should discover each other.",
            )
        )
    return findings


def _configuration_findings(
    local: DiscoveryEnvironment, peer: DiscoveryEnvironment | None
) -> list[DiscoveryFinding]:
    findings = []
    for source, env, other in (("local", local, peer), ("peer", peer, local)):
        if env is None:
            continue
        legacy_localhost = (
            env.localhost_only
            and env.ros_distro != "lyrical"
            and env.rmw != "rmw_zenoh_cpp"
        )
        modern_range = (
            None
            if legacy_localhost
            or env.ros_distro == "humble"
            or env.rmw == "rmw_zenoh_cpp"
            else env.discovery_range
        )
        has_static_peers = env.static_peer_count or (other and other.static_peer_count)
        if (
            modern_range in {"OFF", "invalid"}
            or (
                modern_range == "LOCALHOST"
                and not has_static_peers
                and not env.discovery_server_configured
            )
            or legacy_localhost
        ):
            findings.append(
                DiscoveryFinding(
                    rule_id="NET-003",
                    severity="warning",
                    summary=f"The {source} discovery environment can prevent cross-host discovery.",
                    evidence={
                        "source": source,
                        "automatic_discovery_range": modern_range,
                        "localhost_only": env.localhost_only,
                        "static_peer_count": env.static_peer_count,
                    },
                    check="Check the ROS discovery range or configure the intended static peers.",
                )
            )
        if env.discovery_server_configured and env.rmw and not env.fast_dds:
            findings.append(
                DiscoveryFinding(
                    rule_id="NET-008",
                    severity="warning",
                    summary=f"The {source} environment sets the Fast DDS server with a different RMW.",
                    evidence={
                        "source": source,
                        "rmw": env.rmw,
                        "server_configured": True,
                    },
                    check="Compare the discovery setup to the active middleware configuration.",
                )
            )
    if peer and local.rmw and peer.rmw and local.rmw != peer.rmw:
        findings.append(
            DiscoveryFinding(
                rule_id="NET-002",
                severity="error",
                summary="The paired environments configure different middleware implementations.",
                evidence={"local_rmw": local.rmw, "peer_rmw": peer.rmw},
                check="Repeat with the same RMW on both hosts to isolate discovery differences.",
            )
        )
    if (
        peer
        and local.domain_id is not None
        and local.domain_id == peer.domain_id
        and local.ros_distro
        and peer.ros_distro
        and local.ros_distro != peer.ros_distro
    ):
        findings.append(
            DiscoveryFinding(
                rule_id="NET-010",
                severity="info",
                summary="Different ROS distributions share the paired domain.",
                evidence={
                    "domain_id": local.domain_id,
                    "local_distro": local.ros_distro,
                    "peer_distro": peer.ros_distro,
                },
                check="Use separate domains for different distributions unless interoperation is verified.",
            )
        )
    return findings


def _path_findings(path: DiscoveryPath) -> list[DiscoveryFinding]:
    findings = []
    if path.multicast_received is False:
        findings.append(
            DiscoveryFinding(
                rule_id="NET-004",
                severity="error",
                summary="The listener did not receive the paired multicast probe.",
                evidence={
                    "multicast_port": path.multicast_port,
                    "direction": "initiator_to_listener",
                },
                check="Check multicast on the selected interfaces and subnet or use static discovery.",
            )
        )
    if path.udp_received is False:
        findings.append(
            DiscoveryFinding(
                rule_id="NET-005",
                severity="error",
                summary="TCP pairing succeeded but the paired UDP probe did not reach the listener.",
                evidence={
                    "udp_port": path.udp_port,
                    "direction": "initiator_to_listener",
                },
                check="Check firewall rules, routes and DDS port configuration on the paired path.",
            )
        )
    if path.bridge and path.multicast_received is False and path.udp_received:
        findings.append(
            DiscoveryFinding(
                rule_id="NET-009",
                severity="warning",
                summary="UDP reached the paired listener but multicast did not cross the selected bridge path.",
                evidence={
                    "bridge_reported": True,
                    "multicast_port": path.multicast_port,
                },
                check="Check bridge membership and proxying or configure explicit discovery peers.",
            )
        )
    return findings


def discovery_report(
    local: DiscoveryEnvironment,
    peer: DiscoveryEnvironment | None = None,
    path: DiscoveryPath | None = None,
    *,
    participant_discovery: ParticipantDiscovery | None = None,
) -> DiscoveryReport:
    findings = _domain_findings(local, peer) + _configuration_findings(local, peer)
    if participant_discovery is not None:
        if not local.fast_dds or peer is not None or path is not None:
            raise ValueError("Participant observations require a local Fast DDS check")
        client = participant_discovery in {"client", "super_client"}
        if client != local.discovery_server_configured:
            findings.append(
                DiscoveryFinding(
                    rule_id="NET-008",
                    severity="warning",
                    summary=(
                        "The observed Fast DDS participant uses server discovery while ROS_DISCOVERY_SERVER is unset."
                        if client
                        else "The observed Fast DDS participant uses simple discovery while ROS_DISCOVERY_SERVER is set."
                    ),
                    evidence={
                        "source": "local",
                        "server_configured": local.discovery_server_configured,
                        "participant_discovery": participant_discovery,
                    },
                    check="Compare the node's launch environment and active Fast DDS XML profile with this shell. A profile can select server discovery independently.",
                )
            )
    if path:
        findings.extend(_path_findings(path))
    return DiscoveryReport(
        local=local,
        peer=peer,
        path=path,
        participant_discovery=participant_discovery,
        findings=sorted(findings, key=lambda item: item.rule_id),
    )
