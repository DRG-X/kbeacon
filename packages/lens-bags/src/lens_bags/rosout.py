"""Decode the ROS log messages shared by timeline markers and replay."""

import struct
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from rosbags.serde import SerdeError
from rosbags.typesys.base import TypesysError
from rosbags.typesys.store import Typestore

from lens_bags.messages import decoder
from lens_bags.reader import BagChannel, BagMessage

_LOG_TYPE = "rcl_interfaces/msg/Log"
_LogLevel = Literal["debug", "info", "warning", "error", "fatal", "unknown"]
_LOG_LEVELS: dict[int, _LogLevel] = {
    10: "debug",
    20: "info",
    30: "warning",
    40: "error",
    50: "fatal",
}


@dataclass(frozen=True, slots=True)
class _RecordedLog:
    level: _LogLevel
    logger: str
    message: str


class RosoutReader:
    def __init__(self, ros_distro: str | None, workspace: Path | None) -> None:
        self._ros_distro = ros_distro
        self._workspace = workspace
        self._channel: BagChannel | None = None
        self._decoder: Typestore | None = None

    @staticmethod
    def supports(channel: BagChannel) -> bool:
        return channel.topic == "/rosout" and channel.msgtype == _LOG_TYPE

    def read(self, record: BagMessage) -> _RecordedLog | None:
        try:
            if record.channel is not self._channel:
                self._decoder = None
                self._channel = record.channel
                self._decoder = decoder(
                    record.channel, self._ros_distro, self._workspace
                )
            if self._decoder is None:
                return None
            message = self._decoder.deserialize_cdr(record.data, _LOG_TYPE)
            return _RecordedLog(
                level=_LOG_LEVELS.get(int(message.level), "unknown"),
                logger=str(message.name),
                message=str(message.msg)[:2_048],
            )
        except (
            SerdeError,
            TypesysError,
            struct.error,
            AssertionError,
            ValueError,
            TypeError,
            IndexError,
            AttributeError,
        ):
            return None
