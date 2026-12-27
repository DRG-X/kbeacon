"""Wait for the passive observer's synchronous raw subscriptions and clients."""

from contextlib import ExitStack
from time import sleep

from rclpy.executors import ExternalShutdownException
from rclpy.impl.implementation_singleton import rclpy_implementation

from lens_agent.observer import ObserverNode


class ObserverExecutor:
    """Dispatch a whole ready batch on the thread that owns the observer."""

    def __init__(self, node: ObserverNode) -> None:
        self._node = node
        self._leases = ExitStack()
        self._subscriptions = ()
        self._by_pointer = {}
        self._wait_set = None
        self._size = None

    def shutdown(self) -> None:
        self._wait_set = None
        self._subscriptions = ()
        self._by_pointer.clear()
        self._leases.close()

    def _refresh_subscriptions(self) -> None:
        # Only the owner changes subscriptions. A failed clock or TF worker
        # can also return its subscription to us between waits.
        subscriptions = tuple(
            sub
            for sub in self._node.subscriptions
            if sub.callback_group.can_execute(sub)
        )
        if subscriptions == self._subscriptions:
            return
        self._leases.close()
        self._subscriptions = subscriptions
        self._by_pointer = {}
        for sub in subscriptions:
            self._leases.enter_context(sub.handle)
            self._by_pointer[sub.handle.pointer] = sub

    def spin_once(self, *, timeout_sec: float) -> None:
        context = self._node.context
        if not context.ok():
            raise ExternalShutdownException()
        self._refresh_subscriptions()
        clients = {
            client.handle.pointer: client
            for client in self._node.clients
            if client.callback_group.can_execute(client)
        }
        if not self._subscriptions and not clients:
            sleep(timeout_sec)
            return
        size = len(self._subscriptions), len(clients)
        if self._wait_set is None or self._size != size:
            with context.handle:
                self._wait_set = rclpy_implementation.WaitSet(
                    size[0], 0, 0, size[1], 0, 0, context.handle
                )
            self._size = size
        wait_set = self._wait_set
        with ExitStack() as leases:
            wait_set.clear_entities()
            try:
                for sub in self._subscriptions:
                    wait_set.add_subscription(sub.handle)
                for client in clients.values():
                    leases.enter_context(client.handle)
                    wait_set.add_client(client.handle)
                wait_set.wait(int(timeout_sec * 1_000_000_000))
                if not context.ok():
                    raise ExternalShutdownException()
                for pointer in wait_set.get_ready_entities("client"):
                    client = clients[pointer]
                    header, response = client.handle.take_response(
                        client.srv_type.Response
                    )
                    if header is None:
                        continue
                    try:
                        future = client.get_pending_request(
                            header.request_id.sequence_number
                        )
                    except KeyError:
                        continue  # A timed-out request has already been cancelled.
                    future.set_result(response)
                for pointer in wait_set.get_ready_entities("subscription"):
                    sub = self._by_pointer[pointer]
                    item = sub.handle.take_message(sub.msg_type, True)
                    if item is not None:
                        sub.callback(item[0])
            finally:
                wait_set.clear_entities()
