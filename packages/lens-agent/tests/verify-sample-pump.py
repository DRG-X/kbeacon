"""Verify that an idle sample worker does not retain a discarded payload."""

from contextlib import nullcontext
from threading import Event
from types import SimpleNamespace
from unittest.mock import patch
from weakref import ref

from lens_agent import sample_pump


class OversizedPayload:
    def __len__(self) -> int:
        return 65537


def main() -> None:
    waiting = Event()
    release = Event()
    observed = None

    def take_message(_message_type, _raw):
        nonlocal observed
        assert observed is None, "The worker took a sample more than once"
        payload = OversizedPayload()
        observed = ref(payload)
        return payload, None

    class WaitSet:
        def __init__(self, *_args) -> None:
            self.wait_count = 0

        def clear_entities(self) -> None:
            pass

        def add_subscription(self, _subscription) -> int:
            return 0

        def wait(self, _timeout) -> None:
            self.wait_count += 1
            if self.wait_count > 2:
                waiting.set()
                release.wait(timeout=5)

        def is_ready(self, kind: str, index: int) -> bool:
            assert (kind, index) == ("subscription", 0)
            return self.wait_count == 2

    handle = nullcontext()
    handle.take_message = take_message
    subscription = SimpleNamespace(handle=handle, msg_type=object)
    observer = SimpleNamespace(
        context=SimpleNamespace(handle=nullcontext()), executor=None
    )
    with patch.object(
        sample_pump, "rclpy_implementation", SimpleNamespace(WaitSet=WaitSet)
    ):
        sampler = sample_pump.SamplePump(
            observer,
            subscription,
            sample_pump.PumpCallbacks(),
            pending_limit=2,
            payload_limit=65536,
        )
        try:
            assert waiting.wait(5), "The worker never returned to its wait set"
            assert observed is not None and observed() is None
            [(_, size, payload)] = sampler.drain()
            assert size == 65537 and payload is None
        finally:
            release.set()
            sampler.close()
    print("Idle sample worker discarded oversized bytes and kept sample metadata")


if __name__ == "__main__":
    main()
