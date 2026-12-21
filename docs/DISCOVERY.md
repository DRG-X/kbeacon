# Discovery Doctor

Run the local check from the shell used to launch ROS. The report compares the configured domain, middleware and discovery settings. On Linux it also inspects the current network namespace’s ephemeral port range.

```sh
lens doctor --network
lens doctor --network --json --fail-on warning
```

To check a link, start a one-session listener on an IPv4 address of the receiving computer. Use a trusted network and share the short-lived pairing code with the person running the initiator. The listener waits up to 30 seconds.

```sh
# Listener
lens doctor --network --listen --bind "$LISTENER_IPV4"

# Initiator
read -rs ROSLENS_PAIR_CODE
export ROSLENS_PAIR_CODE
lens doctor --network --peer "$LISTENER_IPV4" --json
unset ROSLENS_PAIR_CODE
```

Use `--pair-port` on both computers to select another control port. The test uses that port for TCP pairing and for a link-local multicast datagram. Unicast UDP defaults to 17775. On the listener, use `--udp-port` to test a specific available port. On either computer, use `--multicast-interface` to choose an interface by its local IPv4 address. Use `--bridge` when assessing a container bridge. Swap roles to measure the reverse direction.

The peers authenticate the exchange with the single-session code. They share an allowlist of environment observations, including counts of static peers and whether a discovery server was configured. Static peer addresses and discovery server addresses stay local. The probe uses a small number of IPv4 packets and leaves ROS and firewall settings unchanged. A missing datagram records an observed path failure. A socket setup or send failure records unavailable evidence. ROS process startup, DDS participant configuration and IPv6 reachability need separate verification.

The current scope covers domain configuration, paired RMW and distro comparisons, discovery scope, discovery-server and RMW mismatches, and directional multicast and UDP reachability. Independent runtime discovery-mode collection and authenticated NET-006 and NET-007 evidence remain open. [Rule pages](rules/index.md) · [Docker Compose fixture](../fixtures/discovery_chaos/)

## Compare a local Fast DDS participant

In the shell whose discovery settings you intend to check, set `RMW_IMPLEMENTATION` to the Fast DDS implementation used by the application. Supply the mode confirmed for that participant by your runtime instrumentation.

```sh
lens doctor --network --participant-discovery simple --json
```

Accepted observations are `simple`, `client` and `super_client`. Omit the argument if the mode is unknown. The option is local only and cannot be combined with pairing. It does not launch a node, inspect another process or collect packets. A configured QoS profile alone may differ from the active mode after Fast DDS processes environment overrides. Technical basis · [Decision table](rules/NET-008.md)
