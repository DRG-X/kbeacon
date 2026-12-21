"""ROS-independent CDR header and selected-field decoding."""

import re
import struct
from collections.abc import Iterator
from pathlib import Path

from rosbags.interfaces import Nodetype
from rosbags.interfaces.typing import Typesdict
from rosbags.typesys import (
    Stores,
    get_types_from_idl,
    get_types_from_msg,
    get_typestore,
)
from rosbags.typesys.base import TypesysError
from rosbags.typesys.store import Typestore

from lens_bags.reader import BagChannel, BagError

_STD_HEADER = "std_msgs/msg/Header"
_TYPE_NAME = re.compile(r"[A-Za-z][A-Za-z0-9_]*/msg/[A-Za-z][A-Za-z0-9_]*")
_MAX_SCHEMA_BYTES = 4 * 1024 * 1024
_STORE_TYPES = {
    "humble": Stores.ROS2_HUMBLE,
    "jazzy": Stores.ROS2_JAZZY,
    "kilted": Stores.ROS2_KILTED,
    "lyrical": Stores.ROS2_LYRICAL,
}


def _embedded(channel: BagChannel) -> Typesdict:
    if not channel.schema:
        return {}
    if channel.schema_encoding == "ros2msg":
        return get_types_from_msg(channel.schema, channel.msgtype)
    if channel.schema_encoding == "ros2idl":
        return get_types_from_idl(channel.schema)
    return {}


def _has_header(store: Typestore, channel: BagChannel) -> bool:
    if channel.encoding != "cdr":
        return False
    try:
        layouts = _embedded(channel)
    except (TypesysError, ValueError, RecursionError):
        return False
    layout = layouts.get(channel.msgtype) or store.fielddefs.get(channel.msgtype)
    return bool(
        layout
        and layout[1]
        and layout[1][0] == ("header", (Nodetype.NAME, _STD_HEADER))
    )


class HeaderReader:
    """Read the first fixed-width header stamp without decoding large message payloads."""

    def __init__(self, ros_distro: str | None):
        self._types = get_typestore(
            _STORE_TYPES.get(ros_distro or "", Stores.ROS2_JAZZY)
        )
        self._state: dict[tuple[str, str, str, str], bool] = {}
        self._last_channel: BagChannel | None = None
        self._enabled = False

    def timestamp(self, channel: BagChannel, payload: bytes) -> int | None:
        if channel is not self._last_channel:
            self._last_channel = channel
            key = (
                channel.msgtype,
                channel.encoding,
                channel.schema_encoding,
                channel.schema,
            )
            if key not in self._state:
                self._state[key] = _has_header(self._types, channel)
            self._enabled = self._state[key]
        if (
            not self._enabled
            or len(payload) < 12
            or payload[0]
            or payload[1] not in (0, 1)
        ):
            return None
        seconds, ns = struct.unpack_from("<iI" if payload[1] else ">iI", payload, 4)
        return seconds * 1_000_000_000 + ns if ns < 1_000_000_000 else None


def _find_definition(typename: str, roots: tuple[Path, ...]) -> str | None:
    if not _TYPE_NAME.fullmatch(typename):
        return None
    package, _, message = typename.split("/")
    relative = f"{package}/msg/{message}.msg"
    for root in roots:
        for candidate in root.rglob(relative):
            resolved = candidate.resolve()
            if not resolved.is_relative_to(root) or not resolved.is_file():
                continue
            with resolved.open("rb") as stream:
                data = stream.read(_MAX_SCHEMA_BYTES + 1)
            if len(data) <= _MAX_SCHEMA_BYTES:
                return data.decode()
    return None


def _dependencies(layouts: Typesdict) -> Iterator[str]:
    for _, fields in layouts.values():
        for _, descriptor in fields:
            match descriptor:
                case Nodetype.NAME, str() as name:
                    yield name
                case Nodetype.ARRAY | Nodetype.SEQUENCE, (
                    (Nodetype.NAME, str() as name),
                    _,
                ):
                    yield name


def decoder(
    channel: BagChannel, ros_distro: str | None, workspace: Path | None
) -> Typestore:
    """Resolve the embedded schema, then workspace and installed custom definitions."""
    if channel.encoding != "cdr":
        raise BagError(
            f"Unsupported message encoding for {channel.topic}: {channel.encoding}"
        )
    builtin = get_typestore(_STORE_TYPES.get(ros_distro or "", Stores.ROS2_JAZZY))
    paths: tuple[Path, ...] = (workspace,) if workspace is not None else ()
    if ros_distro in _STORE_TYPES:
        paths += (Path(f"/opt/ros/{ros_distro}/share"),)
    # Build a channel-local store so one recording's schema cannot replace another's.
    selected = get_typestore(Stores.EMPTY)
    selected.max_sequence_length = 4_000_000
    try:
        layouts = _embedded(channel)
        pending = [channel.msgtype, *_dependencies(layouts)]
        while pending:
            typename = pending.pop()
            if typename in layouts:
                continue
            if typename in builtin.fielddefs:
                additions = {typename: builtin.fielddefs[typename]}
            elif definition := _find_definition(typename, paths):
                additions = get_types_from_msg(definition, typename)
            else:
                raise BagError(
                    f"Missing message definition for {typename}. Select the ROS workspace containing it."
                )
            layouts.update(additions)
            pending.extend(_dependencies(additions))
        selected.register(layouts)
    except (TypesysError, RecursionError, OSError) as exc:
        raise BagError(f"Cannot resolve message type {channel.msgtype}: {exc}") from exc
    return selected
