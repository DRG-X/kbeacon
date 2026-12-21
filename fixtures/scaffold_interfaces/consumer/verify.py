"""Exercise generated Python type support from the installed overlay."""

from builtin_interfaces.msg import Time
from rclpy.serialization import deserialize_message, serialize_message
from scaffold_interfaces.action import CollectStatus
from scaffold_interfaces.msg import StatusSample
from scaffold_interfaces.srv import GetStatus


# The ROS linter for this consumer expects single-quoted strings.
# fmt: off
def main():
    """Round-trip each generated message used by the three interfaces."""
    sample = StatusSample(stamp=Time(sec=42), label='fixture', ready=True)
    for value in (
        sample,
        GetStatus.Request(label=sample.label),
        GetStatus.Response(found=True, sample=sample),
        CollectStatus.Goal(label=sample.label, sample_count=1),
        CollectStatus.Feedback(latest=sample),
        CollectStatus.Result(observed_count=1),
    ):
        if deserialize_message(serialize_message(value), type(value)) != value:
            raise RuntimeError(f'Round trip failed for {type(value).__name__}')
    print('Python serialized and deserialized all six generated message types.')


if __name__ == '__main__':
    main()
# fmt: on
