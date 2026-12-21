# Discovery Doctor Compose fixture

[Jazzy Fast DDS at `062bbd1`](https://github.com/DRG-X/roslens/actions/runs/50660305951/job/156321360370) verified SIMPLE and client announcements on isolated loopback. Both mismatches produced only NET-008. Both matching settings were clean. The healthy bridge and five fault cases also passed.

Run against the locally built Jazzy fixture, using Docker Compose and the locked Python dependencies.

```sh
make integration ROS_DISTRO=jazzy
bash fixtures/discovery_chaos/run.sh
```

The suite runs the production CLI in separate read-only containers on private, internal bridges. The domain, RMW and localhost-only cases change the ROS environment and check the resulting findings. The bridge scenario binds the two multicast endpoints to different internal bridges while keeping the paired unicast path available through the shared bridge. The checks measure the diagnostic exchange and the configured environment. They do not start DDS participants.

For the UDP filter case, provide an authorized local Jazzy image with `iptables` available. Its dedicated container adds a single drop rule to its private namespace and exits with the suite. The required capability applies only to that test container. The fixture tests default RTPS domain 15’s first participant discovery unicast port, 11160. [ROS domain port mapping](https://docs.ros.org/en/jazzy/Concepts/Intermediate/About-Domain-ID.html)

```sh
ROSLENS_FIREWALL_IMAGE=local-authorized-jazzy-iptables:test bash fixtures/discovery_chaos/run.sh
```

The verifier expects NET-001 for the domain case, NET-002 for RMW, NET-003 for localhost-only, NET-004 and NET-009 for isolated multicast, and NET-005 for filtered unicast. An available same-bridge control should receive both datagram types and emit no findings. If the shared bridge itself drops multicast, the fixture retains that finding and reports isolated-bridge causality as pending. The configuration tests still verify their rule identifiers and compare their observed transport results with the control.

Set `ROSLENS_DISCOVERY_REQUIRE_ALL=1` with the firewall fixture image to require every fault and a working same-bridge multicast control. On `main` or `ci/discovery-acceptance` pushes, `[roslens discovery]` requests this strict check on a standard hosted runner.

Hosted checkpoint `29f89dc` passed the healthy same-bridge control and all five faults. The isolated bridge received unicast only. The separate firewall case received multicast only. [Hosted verification](https://github.com/DRG-X/roslens/actions/runs/48776404221)

The earlier rootless Docker Compose run reported NET-001, NET-002 and NET-003 in their respective configuration cases. The additional iptables case accepted the authenticated TCP session and dropped the isolated listener's UDP datagrams. The paired report showed NET-005. Unfiltered controls received UDP. Multicast was absent in both the shared and isolated bridge cases, producing NET-004 in each. The isolated case also produced NET-009. The CLI loopback test independently received both transports and rejected the wrong pairing code.

Run `uv run --locked python fixtures/discovery_chaos/multicast_probe.py` for a transport control that builds a small scratch image with the local C compiler. It uses a loopback-only container and three internal bridges. On rootless Docker 29.9.2 with VFS, both datagram types arrived on loopback. Unicast arrived on both bridge configurations, and multicast was absent on both. The standalone socket control reproduced the local transport result independently of the RosLens CLI and DDS.

Build the optional firewall image from the existing Jazzy test image. The run adds `NET_ADMIN` only to the disposable firewall container. The port filter affects that container's isolated network namespace.

```sh
docker build --pull=false -f fixtures/discovery_chaos/firewall.Dockerfile \
  -t roslens-discovery-firewall:local fixtures/discovery_chaos
ROSLENS_FIREWALL_IMAGE=roslens-discovery-firewall:local \
  bash fixtures/discovery_chaos/run.sh
```

## Mixed ROS distributions

With the pinned Humble and Jazzy images from `make integration ROS_DISTRO=humble` and `make integration ROS_DISTRO=jazzy`, run `uv run --locked python fixtures/discovery_chaos/verify_mixed_distro.py`. The Jazzy listener must receive an actual DDS string from both the Jazzy control and the Humble talker on domain 16. The verifier feeds the processes' reported distro, domain and RMW values into Discovery Doctor. It expects no findings for the Jazzy pair and only NET-010 with exact distro and domain evidence for the mixed pair. The containers share a disposable internal bridge.

On `main` or `ci/discovery-acceptance`, `[roslens mixed distro]` requests the bounded two-image test. Its result covers this topic and middleware pair.

Hosted checkpoint `5275835` received a real Cyclone DDS message in both controls. The Jazzy pair emitted no findings. The Humble talker and Jazzy listener emitted exactly NET-010 and reported domain 16. [Hosted result](https://github.com/DRG-X/roslens/actions/runs/50365161954/job/155377238544)

The same entry point first runs a [separate loopback control](verify_participant.py)
in a read-only container without external networking. A Jazzy Fast DDS
participant has either a SIMPLE profile with a dedicated initial peer or
a client configuration with a dedicated discovery server address. In each
case the fixture requires an RTPS announcement at the configured local
destination. A timeout fails the control. The fixture supplies each
corroborated mode to the production CLI with both shell configurations
and requires exactly two mismatches and two clean controls. A test
receiver establishes an attempted announcement, not server availability.
