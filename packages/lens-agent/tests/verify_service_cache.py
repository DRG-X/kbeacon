"""Exercise the read-only service client's resource lifecycle in a ROS image."""

from datetime import datetime, timezone
from math import isclose, isinf
from typing import cast

from lens_agent.observer import ObserverNode
from lens_agent.readers import NodeReader
from lens_core.models import Node, Service, Snapshot
from lifecycle_msgs.srv import GetState
from rcl_interfaces.msg import ListParametersResult, ParameterType, ParameterValue
from rcl_interfaces.srv import GetParameters, ListParameters
from rclpy.callback_groups import CallbackGroup
from rclpy.task import Future


class Client:
    def __init__(self, name: str, callback_group: CallbackGroup) -> None:
        self.name = name
        self.callback_group = callback_group
        self.future: Future | None = None
        self.request: object | None = None
        self.ready = True

    def service_is_ready(self) -> bool:
        return self.ready

    def call_async(self, request: object) -> Future:
        assert self.future is None or self.future.done()
        self.request = request
        self.future = Future()
        return self.future

    def answer(self, result: object) -> None:
        assert self.future is not None
        self.future.set_result(result)


class Observer:
    def __init__(self) -> None:
        self.created: list[Client] = []
        self.live: dict[str, Client] = {}
        self.peak = 0

    def create_client(
        self, kind: type, name: str, *, callback_group: CallbackGroup
    ) -> Client:
        assert name not in self.live
        assert kind in {GetState, GetParameters, ListParameters}
        client = Client(name, callback_group)
        self.created.append(client)
        self.live[name] = client
        self.peak = max(self.peak, len(self.live))
        return client

    def destroy_client(self, client: Client) -> None:
        assert self.live.pop(client.name) is client
        assert not client.callback_group.can_execute(client)
        assert (
            client.future is None or client.future.done() or client.future.cancelled()
        )


def snapshot(*nodes: Node) -> Snapshot:
    return Snapshot(
        source_id="service-cache-fixture",
        ts=datetime.now(timezone.utc),
        ros_distro="jazzy",
        rmw="rmw_fastrtps_cpp",
        domain_id=77,
        nodes=list(nodes),
    )


def lifecycle_node(name: str) -> Node:
    return Node(
        fqn=f"/{name}",
        name=name,
        namespace="/",
        services=[
            Service(name=f"/{name}/get_state", types=["lifecycle_msgs/srv/GetState"])
        ],
    )


def lifecycle_cache() -> None:
    observer = Observer()
    reader = NodeReader(cast(ObserverNode, observer))
    assert isinf(reader.next_poll(0))
    assert not reader.response_ready()
    graph = snapshot(lifecycle_node("first"))
    reader.update(graph)
    response = GetState.Response()
    response.current_state.label = "active"
    for now in (0.0, 1.2):
        reader.pulse(now)
        client = observer.live["/first/get_state"]
        assert not client.callback_group.can_execute(client)
        assert isclose(reader.next_poll(now), now + 0.04)
        reader.pulse(now + 0.04)
        assert client.callback_group.can_execute(client)
        assert isclose(reader.next_poll(now + 0.04), now + 2.04)
        assert not reader.response_ready()
        client.answer(response)
        assert reader.response_ready()
        reader.pulse(now + 0.08)
        assert not client.callback_group.can_execute(client)
        assert isclose(reader.next_poll(now + 0.08), now + 1.08)
    reader.update(graph)
    assert graph.nodes[0].lifecycle_state == "active"
    assert len(observer.created) == 1

    graph.nodes[0].services.clear()
    reader.update(graph)
    assert not observer.live
    assert isinf(reader.next_poll(now + 1))
    reader.close()


def parameter_cache_and_timeout() -> None:
    observer = Observer()
    reader = NodeReader(cast(ObserverNode, observer))
    graph = snapshot(
        Node(
            fqn="/parameters",
            name="parameters",
            namespace="/",
            services=[
                Service(
                    name="/parameters/list_parameters",
                    types=["rcl_interfaces/srv/ListParameters"],
                ),
                Service(
                    name="/parameters/get_parameters",
                    types=["rcl_interfaces/srv/GetParameters"],
                ),
            ],
        )
    )
    reader.update(graph)
    list_name = "/parameters/list_parameters"
    get_name = "/parameters/get_parameters"
    for now, value in ((0.0, False), (2.0, True)):
        reader.refresh("/parameters")
        reader.pulse(now)
        reader.pulse(now + 0.04)
        observer.live[list_name].answer(
            ListParameters.Response(result=ListParametersResult(names=["use_sim_time"]))
        )
        reader.pulse(now + 0.08)
        reader.pulse(now + 0.12)
        getter = observer.live[get_name]
        assert isinstance(getter.request, GetParameters.Request)
        assert getter.request.names == ["use_sim_time"]
        getter.answer(
            GetParameters.Response(
                values=[
                    ParameterValue(type=ParameterType.PARAMETER_BOOL, bool_value=value)
                ]
            )
        )
        reader.pulse(now + 0.16)
        reader.update(graph)
        assert graph.nodes[0].parameters[0].value is value
    assert len(observer.created) == 2

    reader.refresh("/parameters")
    reader.pulse(4.0)
    reader.pulse(4.04)
    pending = observer.live[list_name].future
    assert pending is not None
    reader.pulse(6.01)
    assert not pending.cancelled()
    reader.pulse(6.05)
    reader.update(graph)
    assert pending.cancelled()
    assert list_name not in observer.live
    assert graph.observations.parameter_service_timeouts == {"/parameters": 1}
    reader.pulse(8.06)
    unready = observer.live[list_name]
    assert unready is not observer.created[0]
    unready.ready = False
    reader.pulse(8.10)
    reader.pulse(10.07)
    reader.update(graph)
    assert unready.future is None
    assert not graph.observations.parameter_service_timeouts

    reader.pulse(12.08)
    reader.pulse(12.12)
    reader.pulse(14.13)
    reader.update(graph)
    assert graph.observations.parameter_service_timeouts == {"/parameters": 1}
    graph.nodes[0].services.clear()
    reader.update(graph)
    assert not graph.observations.parameter_service_timeouts
    reader.close()
    assert not observer.live


def capacity_and_shutdown() -> None:
    observer = Observer()
    reader = NodeReader(cast(ObserverNode, observer))
    reader.update(snapshot(*(lifecycle_node(f"node{i:02}") for i in range(24))))
    response = GetState.Response()
    protected = "/node00/get_state"
    peak_requests = 0
    for step in range(24):
        reader.pulse(step * 0.02)
        live = [
            client
            for client in observer.live.values()
            if client.future is not None and not client.future.done()
        ]
        peak_requests = max(peak_requests, len(live))
        for client in live:
            if client.name != protected:
                client.answer(response)

    assert len(observer.created) == 24
    assert observer.peak == 16
    assert peak_requests == 4
    future = observer.live[protected].future
    assert future is not None and not future.cancelled()
    reader.close()
    reader.close()
    assert future.cancelled()
    assert not observer.live


def discover_only_owned_services() -> None:
    observer = Observer()
    reader = NodeReader(cast(ObserverNode, observer))
    node = lifecycle_node("fixture")
    actual = node.services[0]
    node.services = [
        Service(name="/other/get_state", types=actual.types),
        Service(name=actual.name, types=["std_srvs/srv/Trigger"]),
        Service(name="get_state", types=actual.types),
    ]
    graph = snapshot(node)
    reader.update(graph)
    assert isinf(reader.next_poll(0.0))
    reader.pulse(0.0)
    assert not observer.live

    # Duplicate names follow the last graph record, even when an earlier node has a service.
    reader.update(snapshot(lifecycle_node("fixture"), node))
    assert isinf(reader.next_poll(0.0))
    reader.pulse(0.0)
    assert not observer.live

    node.services.append(actual)
    reader.update(graph)
    assert reader.next_poll(0.0) == 0.0
    reader.pulse(0.0)
    assert set(observer.live) == {actual.name}
    reader.close()


def spread_first_refresh() -> None:
    observer = Observer()
    reader = NodeReader(cast(ObserverNode, observer))
    nodes = []
    for name in ("alpha", "beta", "gamma"):
        node = lifecycle_node(name)
        node.services = [
            Service(
                name=f"/{name}/list_parameters",
                types=["rcl_interfaces/srv/ListParameters"],
            ),
            Service(
                name=f"/{name}/get_parameters",
                types=["rcl_interfaces/srv/GetParameters"],
            ),
        ]
        nodes.append(node)
    graph = snapshot(*nodes)
    reader.update(graph)
    reader.pulse(0.0)
    reader.pulse(0.04)
    empty = ListParameters.Response()
    for node in nodes:
        observer.live[f"{node.fqn}/list_parameters"].answer(empty)
    reader.pulse(0.08)
    # Reordering the graph cannot move existing deadlines.
    reader.update(snapshot(*reversed(nodes)))
    for now, node in zip((40.08, 50.08, 60.08), nodes):
        assert isclose(reader.next_poll(now - 1), now)
        reader.pulse(now)
        reader.pulse(now + 0.04)
        observer.live[f"{node.fqn}/list_parameters"].answer(empty)
        reader.pulse(now + 0.08)
    assert isclose(reader.next_poll(61), 100.16)
    reader.refresh("/gamma")
    assert reader.next_poll(62) == 0.0
    reader.update(snapshot())
    reader.update(graph)
    assert reader.next_poll(63) == 0.0
    reader.close()
    assert not observer.live
    print("Immediate reads, spread first refresh and 60-second repeats passed.")


if __name__ == "__main__":
    lifecycle_cache()
    parameter_cache_and_timeout()
    capacity_and_shutdown()
    discover_only_owned_services()
    spread_first_refresh()
    print(
        "Service cache reuse, refresh, timeout, eviction, and shutdown checks passed."
    )
