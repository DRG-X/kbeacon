"""Decode bounded standard TF messages for the shared transform collector."""

import struct
from collections import OrderedDict
from pathlib import Path

from lens_core.tf_collector import TransformReader
from rosbags.serde import SerdeError
from rosbags.typesys import Stores, get_typestore
from rosbags.typesys.base import TypesysError
from rosbags.typesys.store import Typestore

from lens_bags.messages import decoder
from lens_bags.reader import BagChannel, BagError, BagMessage

TF_MESSAGE = "tf2_msgs/msg/TFMessage"
_MAX_MESSAGE_BYTES = 64 * 1024
_WIRE_TYPES = (
    TF_MESSAGE,
    "geometry_msgs/msg/TransformStamped",
    "geometry_msgs/msg/Transform",
    "geometry_msgs/msg/Quaternion",
    "geometry_msgs/msg/Vector3",
    "std_msgs/msg/Header",
    "builtin_interfaces/msg/Time",
)


class RecordedTransforms:
    def __init__(self, ros_distro: str | None, workspace: Path | None) -> None:
        self.reader = TransformReader()
        self.incomplete = False
        self._ros_distro = ros_distro
        self._workspace = workspace
        self._decoders: OrderedDict[int, tuple[BagChannel, Typestore | None]] = (
            OrderedDict()
        )

    def _decoder(self, channel: BagChannel) -> Typestore:
        key = id(channel)
        cached = self._decoders.get(key)
        if cached is None:
            # Remember rejected schemas too, so replay need not retry every message.
            if len(self._decoders) == 8:
                self._decoders.popitem(last=False)
            self._decoders[key] = (channel, None)
            if len(channel.schema) > _MAX_MESSAGE_BYTES or (
                channel.schema and channel.schema_encoding not in {"ros2msg", "ros2idl"}
            ):
                raise BagError("Unsupported schema encoding for recorded TF")
            store = decoder(channel, self._ros_distro, self._workspace)
            standard = get_typestore(Stores.ROS2_JAZZY)
            if any(
                name not in store.fielddefs
                or store.fielddefs[name][1] != standard.fielddefs[name][1]
                for name in _WIRE_TYPES
            ):
                raise BagError("Recorded TF does not use the standard message layout")
            store.max_sequence_length = 1024
            self._decoders[key] = (channel, store)
            return store
        self._decoders.move_to_end(key)
        if cached[1] is None:
            raise BagError("Recorded TF schema was rejected")
        return cached[1]

    def receive(self, record: BagMessage, arrival: float) -> None:
        if (
            record.channel.msgtype != TF_MESSAGE
            or len(record.data) > _MAX_MESSAGE_BYTES
        ):
            self.incomplete = True
            return
        try:
            message = self._decoder(record.channel).deserialize_cdr(
                record.data, TF_MESSAGE
            )
            if any(
                not 0 <= item.header.stamp.nanosec < 1_000_000_000
                or not 0 < len(item.header.frame_id) <= 256
                or not 0 < len(item.child_frame_id) <= 256
                for item in message.transforms
            ):
                raise BagError("Invalid frame or timestamp in a recorded transform")
            if not self.reader.receive(record.channel.topic, message, arrival):
                self.incomplete = True
        except (
            AttributeError,
            AssertionError,
            IndexError,
            SerdeError,
            TypesysError,
            ValueError,
            struct.error,
        ):
            self.incomplete = True
