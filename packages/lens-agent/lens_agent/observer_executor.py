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
        self._handles = ()
        self._workers = ()
        self._clients = {}
        self._by_pointer = {}
        self._wait_set = None
        self._size = None

    def shutdown(self) -> None:
        self._wait_set = None
        self._handles = ()
        self._workers = ()
        self._clients = {}
        self._by_pointer.clear()
        self._leases.close()

    def refresh_subscriptions(self) -> None:
        # Only the owner thread reconciles and demotes subscriptions. A
        # worker relinquishing a pump is the only change between graph polls.
        subscriptions = []
        workers = []
        for sub in self._node.subscriptions:
            if sub.callback_group.can_execute(sub):
                subscriptions.append(sub)
            else:
                workers.append(sub)
        self._workers = tuple(workers)
        handles = tuple(sub.handle for sub in subscriptions)
        if handles == self._handles:
            return
        self._leases.close()
        self._handles = handles
        self._by_pointer = {}
        for sub in subscriptions:
            self._leases.enter_context(sub.handle)
            self._by_pointer[sub.handle.pointer] = sub

    def refresh_clients(self) -> None:
        # NodeReader submits and retires requests in pulse() on this thread.
        self._clients = {
            client.handle.pointer: client
            for client in self._node.clients
            if client.callback_group.can_execute(client)
        }

    def spin_once(self, *, timeout_sec: float) -> None:
        context = self._node.context
        if not context.ok():
            raise ExternalShutdownException()
        for sub in self._workers:
            if sub.callback_group.can_execute(sub):
                self.refresh_subscriptions()
                break
        clients = self._clients
        if not self._handles and not clients:
            sleep(timeout_sec)
            return
        size = len(self._handles), len(clients)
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
                for handle in self._handles:
                    wait_set.add_subscription(handle)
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
