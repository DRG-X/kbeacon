"""Streaming rosbag2 sources that hold input files open for reading only."""

import struct
from collections.abc import Iterator
from dataclasses import dataclass, replace
from io import BufferedReader, FileIO
from pathlib import Path
from typing import BinaryIO, Literal, TypeAlias, cast

import lz4.frame  # type: ignore[import-untyped]
import zstandard
from apsw import SQLITE_LIMIT_LENGTH, CorruptError
from apsw import Error as ApswError
from lens_core.models import QoS
from mcap.exceptions import EndOfFile, McapError
from mcap.records import (
    Channel,
    Chunk,
    ChunkIndex,
    Footer,
    Header,
    McapRecord,
    Message,
    Schema,
)
from mcap.stream_reader import CRCValidationError, StreamReader, breakup_chunk
from rosbags.interfaces import (
    Connection,
    ConnectionExtRosbag2,
    MessageDefinitionFormat,
    Qos,
)
from rosbags.interfaces import QosTime as RecordedQosTime
from rosbags.rosbag2 import Reader, ReaderError
from rosbags.rosbag2.metadata import parse_qos
from rosbags.rosbag2.storage_sqlite3 import Sqlite3Reader
from ruamel.yaml import YAML
from ruamel.yaml.error import YAMLError

_MAX_RECORD_BYTES = 64 * 1024 * 1024
_MAX_METADATA_BYTES = 8 * 1024 * 1024


class BagError(ValueError):
    """An unsupported, unsafe, or unreadable bag."""


class BagIntegrityError(BagError):
    """A BAG-010 failure that prevents a complete index."""

    def __init__(self, path: Path, reason: str) -> None:
        self.problem = f"BAG-010 · {reason}"
        super().__init__(f"Could not read {path.name}: {self.problem}")


class _McapFile(BufferedReader):
    def read(self, size: int = -1, /) -> bytes:
        # The MCAP reader otherwise accepts nonempty short reads from files.
        data = super().read(size)
        if size >= 0 and len(data) != size:
            raise EndOfFile()
        return data


@dataclass(frozen=True, slots=True)
class BagSource:
    path: Path
    files: tuple[Path, ...]
    storage: Literal["mcap", "sqlite3"]
    metadata: Path | None = None
    ros_distro: str | None = None


@dataclass(frozen=True, slots=True)
class BagChannel:
    topic: str
    msgtype: str
    encoding: str
    schema: str = ""
    schema_encoding: str = ""
    qos: tuple[QoS, ...] = ()


@dataclass(frozen=True, slots=True)
class BagMessage:
    channel: BagChannel
    log_ns: int
    data: bytes
    publish_ns: int | None = None


@dataclass(frozen=True, slots=True)
class BagIssue:
    detail: str


BagRecord: TypeAlias = BagChannel | BagMessage | BagIssue


def open_source(path: str | Path) -> BagSource:
    """Identify a ROS bag, keeping split storage paths inside its directory."""
    candidate = Path(path).expanduser()
    if not candidate.exists():
        raise BagError(f"Bag does not exist: {candidate}")
    location = candidate.resolve()
    if location.is_file() and location.suffix == ".mcap":
        return BagSource(location, (location,), "mcap")
    if location.is_file() and location.suffix == ".db3":
        return BagSource(location, (location,), "sqlite3")
    if not location.is_dir():
        raise BagError(
            "Expected an MCAP file, SQLite storage file, or rosbag2 directory"
        )

    metadata = location / "metadata.yaml"
    if not metadata.exists() and not metadata.is_symlink():
        raise BagIntegrityError(location, "The bag directory has no metadata.yaml.")
    if not metadata.is_file() or not metadata.resolve().is_relative_to(location):
        raise BagError("Bag directory requires a metadata.yaml within the directory")
    with metadata.open("rb") as stream:
        data = stream.read(_MAX_METADATA_BYTES + 1)
    if len(data) > _MAX_METADATA_BYTES:
        raise BagError("Bag metadata exceeds the maximum metadata size")
    try:
        info = YAML(typ="safe").load(data)["rosbag2_bagfile_information"]
        storage = info["storage_identifier"]
        names = info["relative_file_paths"]
        compression = (info.get("compression_mode") or "none").lower()
        ros_distro = info.get("ros_distro") or None
    except (AttributeError, KeyError, TypeError, YAMLError) as exc:
        raise BagError("Invalid rosbag2 metadata.yaml") from exc
    if storage not in ("mcap", "sqlite3"):
        raise BagError(f"Unsupported rosbag2 storage: {storage}")
    if compression != "none":
        raise BagError(
            "Externally compressed rosbag2 storage needs decompression before indexing"
        )
    if (
        not isinstance(names, list)
        or not names
        or not all(isinstance(name, str) for name in names)
    ):
        raise BagError("Bag metadata must list its split storage files")
    if ros_distro is not None and not isinstance(ros_distro, str):
        raise BagError("ROS distribution in metadata must be a string")
    extension = ".mcap" if storage == "mcap" else ".db3"
    files = []
    for name in names:
        if Path(name).is_absolute():
            raise BagError(f"Bag metadata must use relative file paths: {name}")
        try:
            split = (location / name).resolve()
        except (OSError, RuntimeError, ValueError) as exc:
            raise BagError(
                f"Invalid split storage path in bag metadata: {name!r}"
            ) from exc
        if (
            not split.is_relative_to(location)
            or not split.is_file()
            or split.suffix != extension
        ):
            raise BagError(f"Invalid split storage path in bag metadata: {name}")
        files.append(split)
    if len(set(files)) != len(files):
        raise BagError("Bag metadata lists the same storage file more than once")
    return BagSource(
        location, tuple(files), storage, metadata=metadata, ros_distro=ros_distro
    )


def _duration_ms(duration: RecordedQosTime) -> float | None:
    # DDS and rmw both expose sentinel values for infinite duration.
    ns = duration.sec * 1_000_000_000 + duration.nsec
    if ns < 0 or duration.sec >= 2**31 - 1:
        return None
    return ns / 1_000_000


def _qos(profile: Qos) -> QoS:
    values = {
        "history": profile.history.name.lower(),
        "depth": profile.depth,
        "reliability": profile.reliability.name.lower(),
        "durability": profile.durability.name.lower(),
        "deadline_ms": _duration_ms(profile.deadline),
        "lifespan_ms": _duration_ms(profile.lifespan),
        "liveliness": profile.liveliness.name.lower(),
        "liveliness_lease_ms": _duration_ms(profile.liveliness_lease_duration),
    }
    if values["liveliness"] == "manual_by_node":
        values["liveliness"] = "unknown"
    return QoS.model_validate(values)


def _sqlite_channel(connection: Connection) -> BagChannel:
    ext = connection.ext
    if not isinstance(ext, ConnectionExtRosbag2):
        raise BagError("Expected a rosbag2 connection in SQLite storage")
    formats = {
        MessageDefinitionFormat.MSG: "ros2msg",
        MessageDefinitionFormat.IDL: "ros2idl",
    }
    return BagChannel(
        topic=connection.topic,
        msgtype=connection.msgtype,
        encoding=ext.serialization_format,
        schema=connection.msgdef.data,
        schema_encoding=formats.get(connection.msgdef.format, ""),
        qos=tuple(map(_qos, ext.offered_qos_profiles)),
    )


def _read_sqlite(
    path: Path, topic: str | None, start_ns: int | None, end_ns: int | None
) -> Iterator[BagRecord]:
    # Rosbags builds SQLite's read-only URI internally from the literal path.
    if any(character in str(path) for character in "?%#"):
        raise BagError(
            f"SQLite bag path contains characters reserved in SQLite file URIs: {path}"
        )
    if any(
        path.with_name(path.name + suffix).exists() for suffix in ("-wal", "-journal")
    ):
        raise BagError(
            f"Close the SQLite bag recorder or consolidate its journal before reading: {path}"
        )
    with Reader(path) as reader:
        storage = reader.storage
        if not isinstance(storage, Sqlite3Reader) or storage.dbconn is None:
            raise BagError("Rosbags did not open a SQLite storage connection")
        storage.dbconn.limit(SQLITE_LIMIT_LENGTH, _MAX_RECORD_BYTES)
        connections = [
            item for item in reader.connections if topic is None or item.topic == topic
        ]
        channels = {item.id: _sqlite_channel(item) for item in connections}
        yield from channels.values()
        if not connections:
            return
        where: list[str] = []
        values: list[int] = []
        if topic is not None:
            where.append(f"topic_id IN ({','.join('?' for _ in channels)})")
            values.extend(channels)
        if start_ns is not None:
            where.append("timestamp >= ?")
            values.append(start_ns)
        if end_ns is not None:
            where.append("timestamp < ?")
            values.append(end_ns)
        condition = " WHERE " + " AND ".join(where) if where else ""
        # SQLite's message ID preserves write order, including reordered stamps.
        rows = storage.dbconn.execute(
            f"SELECT topic_id, timestamp, data FROM messages{condition} ORDER BY id",
            values,
        )
        for channel_id, timestamp, payload in cast(
            "Iterator[tuple[int, int, bytes]]", rows
        ):
            if channel_id not in channels:
                raise BagError(
                    f"SQLite message refers to undefined channel {channel_id}"
                )
            yield BagMessage(channels[channel_id], timestamp, payload)


def _chunk_records(chunk: Chunk, path: Path) -> Iterator[McapRecord]:
    size = chunk.uncompressed_size
    if size > _MAX_RECORD_BYTES:
        raise BagError("MCAP chunk exceeds the maximum uncompressed record size")
    if chunk.compression not in {"zstd", "lz4", ""}:
        raise BagError(f"Unsupported MCAP chunk compression: {chunk.compression}")
    failure = "An MCAP chunk could not be decoded or failed its checksum."
    try:
        yield from _decode_chunk(chunk, size)
    except (
        EndOfFile,
        CRCValidationError,
        struct.error,
        RuntimeError,
        zstandard.ZstdError,
    ) as exc:
        raise BagIntegrityError(path, failure) from exc


def _decode_chunk(chunk: Chunk, size: int) -> Iterator[McapRecord]:
    if chunk.compression == "zstd":
        with zstandard.ZstdDecompressor().stream_reader(chunk.data) as stream:
            payload = stream.read(size + 1)
    elif chunk.compression == "lz4":
        decoder = lz4.frame.LZ4FrameDecompressor()
        payload = decoder.decompress(chunk.data, max_length=size + 1)
        if not decoder.eof or decoder.unused_data:
            raise RuntimeError("Invalid LZ4 frame in MCAP chunk")
    else:
        payload = chunk.data
    if len(payload) != size:
        raise RuntimeError(
            "MCAP chunk size does not match its declared uncompressed size"
        )
    yield from breakup_chunk(
        replace(chunk, compression="", data=payload), validate_crc=True
    )


def _mcap_records(stream: BinaryIO, path: Path) -> Iterator[McapRecord]:
    reader = StreamReader(
        stream,
        emit_chunks=True,
        validate_crcs=True,
        record_size_limit=_MAX_RECORD_BYTES,
    )
    for record in reader.records:
        yield record
        if isinstance(record, Chunk):
            yield from _chunk_records(record, path)


def _read_mcap(
    path: Path, topic: str | None, start_ns: int | None, end_ns: int | None
) -> Iterator[BagRecord]:
    with _McapFile(FileIO(path, "r")) as stream:
        records = _mcap_records(stream, path)
        header = next(records, None)
        if not isinstance(header, Header) or header.profile not in ("ros2", ""):
            raise BagError("Expected a rosbag2-compatible MCAP header")
        schemas: dict[int, Schema] = {}
        channels: dict[int, BagChannel] = {}
        chunk_count = 0
        index_count = 0
        for record in records:
            if isinstance(record, Schema):
                schemas[record.id] = record
            elif isinstance(record, Channel):
                if record.id in channels or (
                    topic is not None and topic != record.topic
                ):
                    continue
                schema = schemas.get(record.schema_id)
                if record.schema_id and schema is None:
                    raise BagError(
                        f"MCAP channel {record.topic} refers to an undefined schema"
                    )
                metadata_qos = record.metadata.get("offered_qos_profiles", "")
                try:
                    profiles = tuple(map(_qos, parse_qos(metadata_qos)))
                except (ReaderError, TypeError, ValueError, KeyError) as exc:
                    yield BagIssue(
                        f"Could not parse recorded QoS for {record.topic}: {exc}"
                    )
                    profiles = ()
                channel = BagChannel(
                    record.topic,
                    schema.name if schema else "unknown",
                    record.message_encoding,
                    schema.data.decode() if schema else "",
                    schema.encoding if schema else "",
                    profiles,
                )
                channels[record.id] = channel
                yield channel
            elif isinstance(record, Message):
                if start_ns is not None and record.log_time < start_ns:
                    continue
                if end_ns is not None and record.log_time >= end_ns:
                    continue
                message_channel = channels.get(record.channel_id)
                if message_channel is not None:
                    yield BagMessage(
                        message_channel,
                        record.log_time,
                        record.data,
                        record.publish_time,
                    )
                elif topic is None:
                    raise BagError(
                        f"MCAP message refers to undefined channel {record.channel_id}"
                    )
            elif isinstance(record, Chunk):
                chunk_count += 1
            elif isinstance(record, ChunkIndex):
                index_count += 1
            elif isinstance(record, Footer):
                if not record.summary_start:
                    yield BagIssue(f"{path.name} has no MCAP summary section")
                elif chunk_count != index_count:
                    yield BagIssue(
                        f"{path.name} has {chunk_count} MCAP chunks and {index_count} chunk indexes"
                    )


def read_records(
    source: BagSource,
    *,
    topic: str | None = None,
    start_ns: int | None = None,
    end_ns: int | None = None,
) -> Iterator[BagRecord]:
    """Yield channel definitions and stored messages in source reader order."""
    read = _read_mcap if source.storage == "mcap" else _read_sqlite
    for path in source.files:
        try:
            yield from read(path, topic, start_ns, end_ns)
        except BagIntegrityError:
            raise
        except EndOfFile as exc:
            raise BagIntegrityError(path, "The MCAP file is truncated.") from exc
        except CRCValidationError as exc:
            raise BagIntegrityError(path, "The MCAP data checksum failed.") from exc
        except (CorruptError, ReaderError) as exc:
            if isinstance(exc, CorruptError) or isinstance(exc.__cause__, CorruptError):
                raise BagIntegrityError(
                    path, "The SQLite recording is corrupt."
                ) from exc
            raise BagError(f"Could not read {path.name}: {exc}") from exc
        except (
            OSError,
            ApswError,
            McapError,
            ValueError,
            RuntimeError,
            struct.error,
            zstandard.ZstdError,
        ) as exc:
            raise BagError(f"Could not read {path.name}: {exc}") from exc
