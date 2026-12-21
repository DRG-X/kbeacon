"""Discovery findings distinguish configured settings and observed probe results."""

from lens_core.rules.network import (
    DiscoveryPath,
    discovery_environment,
    discovery_report,
)


def test_healthy_configuration_and_unavailable_path_do_not_imply_failure() -> None:
    local = discovery_environment(
        {"ROS_DISTRO": "jazzy", "RMW_IMPLEMENTATION": "rmw_cyclonedds_cpp"}
    )
    assert local.domain_id == 0
    assert not discovery_report(local, local).findings
    assert not discovery_report(
        local, local, DiscoveryPath(multicast_port=17774, udp_port=17775)
    ).findings


def test_domain_checks_use_default_mapping_and_observed_ephemeral_interval() -> None:
    linux_ports = (32768, 60999)
    for domain in ("101", "215", "232"):
        local = discovery_environment(
            {"ROS_DOMAIN_ID": domain}, ephemeral_ports=linux_ports
        )
        assert not discovery_report(local).findings
    for domain in ("unsafe", "233", "102"):
        local = discovery_environment(
            {"ROS_DOMAIN_ID": domain}, ephemeral_ports=linux_ports
        )
        assert {item.rule_id for item in discovery_report(local).findings} == {
            "NET-001"
        }
    other = discovery_environment({"ROS_DOMAIN_ID": "29"})
    assert {item.rule_id for item in discovery_report(local, other).findings} == {
        "NET-001"
    }


def test_paired_env_reports_middleware_and_mixed_distro_without_leaking_peer_addresses() -> (
    None
):
    local = discovery_environment(
        {
            "ROS_DISTRO": "jazzy",
            "RMW_IMPLEMENTATION": "rmw_cyclonedds_cpp",
            "ROS_DISCOVERY_SERVER": "server.internal:11811",
        }
    )
    peer = discovery_environment(
        {
            "ROS_DISTRO": "lyrical",
            "RMW_IMPLEMENTATION": "rmw_fastrtps_cpp",
            "ROS_AUTOMATIC_DISCOVERY_RANGE": "LOCALHOST",
            "ROS_STATIC_PEERS": "robot.internal; 192.0.2.20;",
            "PRIVATE_KEY": "fake-secret",
        }
    )
    report = discovery_report(local, peer)
    assert [item.rule_id for item in report.findings] == [
        "NET-002",
        "NET-008",
        "NET-010",
    ]
    assert peer.static_peer_count == 2
    document = report.model_dump_json()
    assert not any(
        secret in document
        for secret in ("robot.internal", "server.internal", "fake-secret")
    )


def test_discovery_scope_reports_restriction_with_distro_and_peer_context() -> None:
    healthy = discovery_environment(
        {"ROS_DISTRO": "jazzy", "ROS_AUTOMATIC_DISCOVERY_RANGE": "SUBNET"}
    )
    for env in (
        {"ROS_LOCALHOST_ONLY": "1", "ROS_DISTRO": "humble"},
        {
            "ROS_LOCALHOST_ONLY": "1",
            "ROS_DISTRO": "jazzy",
            "ROS_AUTOMATIC_DISCOVERY_RANGE": "SUBNET",
            "ROS_STATIC_PEERS": "ignored",
        },
        {
            "ROS_AUTOMATIC_DISCOVERY_RANGE": "OFF",
            "ROS_DISTRO": "jazzy",
            "ROS_STATIC_PEERS": "peer",
        },
        {"ROS_AUTOMATIC_DISCOVERY_RANGE": "bad", "ROS_DISTRO": "jazzy"},
    ):
        assert "NET-003" in {
            item.rule_id
            for item in discovery_report(healthy, discovery_environment(env)).findings
        }
    for env in (
        {"ROS_AUTOMATIC_DISCOVERY_RANGE": "OFF", "ROS_DISTRO": "humble"},
        {"ROS_LOCALHOST_ONLY": "1", "ROS_DISTRO": "lyrical"},
        {"ROS_AUTOMATIC_DISCOVERY_RANGE": "OFF", "RMW_IMPLEMENTATION": "rmw_zenoh_cpp"},
    ):
        assert "NET-003" not in {
            item.rule_id
            for item in discovery_report(healthy, discovery_environment(env)).findings
        }


def test_path_failures_report_bridge_and_udp_only_when_observed() -> None:
    local = discovery_environment({})
    bridge = discovery_report(
        local,
        local,
        DiscoveryPath(
            multicast_port=17774,
            udp_port=17775,
            multicast_received=False,
            udp_received=True,
            bridge=True,
        ),
    )
    assert [item.rule_id for item in bridge.findings] == ["NET-004", "NET-009"]
    blocked = discovery_report(
        local,
        local,
        DiscoveryPath(
            multicast_port=17774, udp_port=7410, udp_received=False, bridge=True
        ),
    )
    assert [item.rule_id for item in blocked.findings] == ["NET-005"]
    assert blocked.findings[0].evidence["udp_port"] == 7410


def test_net008_compares_observed_fast_dds_mode_in_both_directions():
    for configured in (True, False):
        local = discovery_environment(
            {
                "RMW_IMPLEMENTATION": "rmw_fastrtps_cpp",
                "ROS_DISCOVERY_SERVER": "secret.example:11811" if configured else "",
            }
        )
        assert discovery_report(local).findings == []
        for observed in ("simple", "client", "super_client"):
            report = discovery_report(local, participant_discovery=observed)
            assert "secret.example" not in report.model_dump_json()
            if configured == (observed != "simple"):
                assert report.findings == []
            else:
                assert len(report.findings) == 1
                finding = report.findings[0]
                assert finding.rule_id == "NET-008" and finding.severity == "warning"
                assert finding.evidence == {
                    "source": "local",
                    "server_configured": configured,
                    "participant_discovery": observed,
                }
