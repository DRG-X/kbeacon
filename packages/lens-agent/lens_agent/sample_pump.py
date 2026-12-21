"""Receive high-rate internal samples with a dedicated ROS wait set."""

import logging
import time
from collections import deque
from threading import Event, Lock, Thread

from rclpy.callback_groups import ReentrantCallbackGroup
from rclpy.impl.implementation_singleton import rclpy_implementation
from rclpy.subscription import Subscription

from lens_agent.observer import ObserverNode

_WAIT_NS = 50_000_000
_LOG = logging.getLogger(__name__)


class PumpCallbacks(ReentrantCallbackGroup):
    def __init__(self) -> None:
        super().__init__()
        self.worker_active = Event()

    def can_execute(self, entity) -> bool:
        return not self.worker_active.is_set()


class SamplePump:
    """Queue bounded raw samples for the observer to process on its usual thread."""

    def __init__(
        self,
        observer: ObserverNode,
        subscription: Subscription,
        group: PumpCallbacks,
        *,
        pending_limit: int,
        payload_limit: int,
    ) -> None:
        self._observer = observer
        self.subscription = subscription
        self._group = group
        self._payload_limit = payload_limit
        self._stop = Event()
        self._lock = Lock()
        self._pending: deque[tuple[float, int, bytes | None]] = deque(
            maxlen=pending_limit
        )
        self._thread = Thread(target=self._run, name="lens-sampler", daemon=True)
        group.worker_active.set()
        try:
            self._thread.start()
        except RuntimeError:
            group.worker_active.clear()

    def drain(self) -> tuple[tuple[float, int, bytes | None], ...]:
        with self._lock:
            samples = tuple(self._pending)
            self._pending.clear()
        return samples

    def close(self) -> None:
        self._stop.set()
        if self._thread.ident is not None:
            self._thread.join()

    def _run(self) -> None:
        context = self._observer.context
        sub = self.subscription
        try:
            handle = sub.handle
            message_type = sub.msg_type
            with context.handle, handle:
                wait_set = rclpy_implementation.WaitSet(
                    1, 0, 0, 0, 0, 0, context.handle
                )
                while not self._stop.is_set():
                    wait_set.clear_entities()
                    slot = wait_set.add_subscription(handle)
                    wait_set.wait(_WAIT_NS)
                    if wait_set.is_ready("subscription", slot):
                        item = handle.take_message(message_type, True)
                        if item is not None:
                            arrival = time.monotonic()
                            payload = item[0]
                            size = len(payload)
                            sample = (
                                arrival,
                                size,
                                payload if size <= self._payload_limit else None,
                            )
                            # Leave discarded bytes behind before the next wait.
                            del item, payload
                            with self._lock:
                                self._pending.append(sample)
        except Exception as exc:
            _LOG.debug("Sample wait set released after %s", type(exc).__name__)
        finally:
            self._group.worker_active.clear()
            executor = self._observer.executor
            if not self._stop.is_set() and executor is not None:
                executor.wake()
