"""Generate equivalent MCAP and SQLite rosbag2 data without a ROS install."""

from argparse import ArgumentParser
from pathlib import Path

from mcap.writer import CompressionType, IndexType
from mcap.writer import Writer as McapWriter
from mcap_ros2.writer import Writer as McapRosWriter
from rosbags.rosbag2 import Writer as SqliteWriter
from rosbags.typesys import Stores, get_typestore

SECOND = 1_000_000_000
BASE = 1_700_000_000 * SECOND
READING = "sensor_fixture/msg/Reading"
FLOAT = "std_msgs/msg/Float64"
SCHEMA = "std_msgs/Header header\nfloat64 reading\nfloat64[] samples\n"
QOS_YAML = """\
- history: keep_last
  depth: 5
  reliability: best_effort
  durability: volatile
  deadline: {sec: 2147483647, nsec: 4294967295}
  lifespan: {sec: 2147483647, nsec: 4294967295}
  liveliness: automatic
  liveliness_lease_duration: {sec: 2147483647, nsec: 4294967295}
  avoid_ros_namespace_conventions: false
"""


def generate(output: Path) -> None:
    from numpy import array
    from rosbags.rosbag2.metadata import parse_qos
    from rosbags.typesys import get_types_from_msg

    output.mkdir(parents=True, exist_ok=True)
    store = get_typestore(Stores.ROS2_JAZZY)
    store.register(get_types_from_msg(SCHEMA, READING))
    reading = store.types[READING]
    scalar = store.types[FLOAT]
    timestamp = store.types["builtin_interfaces/msg/Time"]
    header = store.types["std_msgs/msg/Header"]

    with (
        (output / "sample.mcap").open("xb") as file,
        SqliteWriter(output / "sqlite", version=9) as sqlite,
    ):
        mcap = McapWriter(file, compression=CompressionType.ZSTD, chunk_size=280)
        mcap.start(profile="ros2", library="RosLens bag test fixture")
        channels = {}
        for topic, typename in (("/reading", READING), ("/status", FLOAT)):
            definition, _ = store.generate_msgdef(typename)
            schema = mcap.register_schema(typename, "ros2msg", definition.encode())
            mcap_channel = mcap.register_channel(
                topic, "cdr", schema, metadata={"offered_qos_profiles": QOS_YAML}
            )
            sqlite_channel = sqlite.add_connection(
                topic,
                typename,
                typestore=store,
                offered_qos_profiles=parse_qos(QOS_YAML),
            )
            channels[topic] = (mcap_channel, sqlite_channel)

        def write(topic: str, typename: str, offset: int, payload: object) -> None:
            published = BASE + offset - 10_000_000
            data = store.serialize_cdr(payload, typename)
            mcap_channel, sqlite_channel = channels[topic]
            mcap.add_message(mcap_channel, BASE + offset, bytes(data), published)
            sqlite.write(sqlite_channel, BASE + offset, data)

        for offset, value in ((0, 1), (SECOND // 2, 4), (SECOND, -2), (5 * SECOND, 3)):
            stamped = BASE + offset - 10_000_000
            stamp = timestamp(*divmod(stamped, SECOND))
            write(
                "/reading",
                READING,
                offset,
                reading(
                    header(stamp, "fixture"),
                    float(value),
                    array([value, -value], dtype="f8"),
                ),
            )
        write("/status", FLOAT, 6 * SECOND, scalar(12.0))
        mcap.finish()

    with (
        (output / "lz4.mcap").open("xb") as file,
        McapRosWriter(file, compression=CompressionType.LZ4) as writer,
    ):
        float_schema = writer.register_msgdef(FLOAT, "float64 data\n")
        writer.write_message("/status", float_schema, {"data": 12.0}, log_time=BASE)

    generate_anomalies(output)
    generate_timestamp_offsets(output)
    generate_signal_recording(output, fault=False)
    generate_signal_recording(output, fault=True)
    generate_transform_parent_recording(output, fault=False)
    generate_transform_parent_recording(output, fault=True)
    generate_rosout_recording(output)
    generate_flatline_recording(output, fault=False)
    generate_flatline_recording(output, fault=True)


def generate_dense_plot(path: Path) -> None:
    """Record 100,000 samples with two extreme values in the same time bucket."""
    store = get_typestore(Stores.ROS2_JAZZY)
    scalar = store.types[FLOAT]
    with path.open("xb") as file:
        writer = McapWriter(file, compression=CompressionType.ZSTD)
        writer.start(profile="ros2", library="RosLens plot benchmark")
        schema = writer.register_schema(FLOAT, "ros2msg", b"float64 data\n")
        channel = writer.register_channel("/wave", "cdr", schema)
        for index in range(100_000):
            value = {50_001: -1e308, 50_002: 1e308}.get(index, float(index % 23))
            stamp = BASE + index * 1_000_000
            payload = store.serialize_cdr(scalar(value), FLOAT)
            writer.add_message(channel, stamp, bytes(payload), stamp)
        writer.finish()


def generate_anomalies(output: Path) -> None:
    store = get_typestore(Stores.ROS2_JAZZY)
    scalar = store.types[FLOAT]
    with (
        (output / "anomalies.mcap").open("xb") as file,
        SqliteWriter(output / "anomalies_sqlite", version=9) as sqlite,
    ):
        mcap = McapWriter(
            file,
            use_chunking=False,
            repeat_schemas=False,
            repeat_channels=False,
            use_statistics=False,
            use_summary_offsets=False,
            index_types=IndexType.NONE,
        )
        mcap.start(profile="ros2", library="RosLens bag test fixture")
        schema = mcap.register_schema(FLOAT, "ros2msg", b"float64 data\n")
        channels = {}
        for topic in ("/dropout", "/flow", "/timing", "/invalid", "/corrupt"):
            channels[topic] = (
                mcap.register_channel(topic, "cdr", schema),
                sqlite.add_connection(topic, FLOAT, typestore=store),
            )

        def write(topic: str, offset: int, value: float) -> None:
            timestamp = BASE + offset
            data = (
                b"\x00"
                if topic == "/corrupt"
                else store.serialize_cdr(scalar(value), FLOAT)
            )
            mcap_channel, sqlite_channel = channels[topic]
            mcap.add_message(mcap_channel, timestamp, bytes(data), timestamp)
            sqlite.write(sqlite_channel, timestamp, data)

        for offset in (0, SECOND // 2, SECOND, 5 * SECOND):
            write("/dropout", offset, 10.0)
        for second in range(10):
            samples = 4 if second < 5 else 1
            for sample in range(samples):
                write(
                    "/flow", second * SECOND + sample * SECOND // samples, float(sample)
                )
        for offset in (2 * SECOND, SECOND, SECOND):
            write("/timing", offset, 8.0)
        write("/invalid", 3 * SECOND, float("nan"))
        write("/corrupt", 4 * SECOND, 0.0)
        mcap.finish()


def generate_timestamp_offsets(output: Path) -> None:
    store = get_typestore(Stores.ROS2_JAZZY)
    stamped_type = "geometry_msgs/msg/PointStamped"
    point_stamped = store.types[stamped_type]
    point = store.types["geometry_msgs/msg/Point"](0.0, 0.0, 0.0)
    header = store.types["std_msgs/msg/Header"]
    timestamp = store.types["builtin_interfaces/msg/Time"]
    exceed = SECOND + 1
    offsets = {
        "/alternating": (
            SECOND // 2,
            exceed,
            -exceed,
            exceed,
            -exceed,
            exceed,
            -exceed,
            -SECOND // 2,
        ),
        "/within_limit": (0, SECOND - 1, -(SECOND - 1), 0, 0, 0, 0, 0),
        "/sparse": (SECOND // 2, exceed, -exceed, -SECOND // 2, 0, 0, 0, 0),
        "/large_mean": (0, 8 * SECOND, 0, 0, 0, 0, 0, 0),
        "/header_order": (
            0,
            0,
            -3 * SECOND // 4,
            3 * SECOND // 4,
            0,
            -SECOND // 2,
            SECOND // 2,
            0,
        ),
        "/unset_header": (BASE + 37, BASE + SECOND + 37),
        "/unreadable_header": (-3 * SECOND, None, 0),
    }
    with (
        (output / "timestamp_offsets.mcap").open("xb") as file,
        SqliteWriter(output / "timestamp_offsets_sqlite", version=9) as sqlite,
    ):
        mcap = McapWriter(file, compression=CompressionType.ZSTD)
        mcap.start(profile="ros2", library="RosLens bag test fixture")
        definition, _ = store.generate_msgdef(stamped_type)
        schema = mcap.register_schema(stamped_type, "ros2msg", definition.encode())
        channels = {
            topic: (
                mcap.register_channel(topic, "cdr", schema),
                sqlite.add_connection(topic, stamped_type, typestore=store),
            )
            for topic in offsets
        }
        for index in range(8):
            log_ns = BASE + index * SECOND + 37
            for topic, values in offsets.items():
                if index >= len(values):
                    continue
                offset = values[index]
                stamp = (
                    timestamp(0, SECOND)
                    if offset is None
                    else timestamp(*divmod(log_ns - offset, SECOND))
                )
                message = point_stamped(header(stamp, "fixture"), point)
                data = store.serialize_cdr(message, stamped_type)
                mcap_channel, sqlite_channel = channels[topic]
                mcap.add_message(mcap_channel, log_ns, bytes(data), log_ns)
                sqlite.write(sqlite_channel, log_ns, data)
        mcap.finish()


def generate_signal_recording(output: Path, *, fault: bool) -> None:
    """Generate matched control and fault recordings for bag signal checks."""
    from numpy import zeros

    label = "signals_fault" if fault else "signals_healthy"
    store = get_typestore(Stores.ROS2_JAZZY)
    pose_type = "geometry_msgs/msg/PoseWithCovarianceStamped"
    tf_type = "tf2_msgs/msg/TFMessage"
    clock_type = "rosgraph_msgs/msg/Clock"
    string_type = "std_msgs/msg/String"
    time = store.types["builtin_interfaces/msg/Time"]
    header = store.types["std_msgs/msg/Header"]
    point = store.types["geometry_msgs/msg/Point"]
    orientation = store.types["geometry_msgs/msg/Quaternion"](0.0, 0.0, 0.0, 1.0)
    vector = store.types["geometry_msgs/msg/Vector3"](0.0, 0.0, 0.0)
    pose = store.types["geometry_msgs/msg/Pose"]
    pose_covariance = store.types["geometry_msgs/msg/PoseWithCovariance"]
    transform = store.types["geometry_msgs/msg/Transform"](vector, orientation)
    stamped_transform = store.types["geometry_msgs/msg/TransformStamped"]
    string = store.types[string_type]

    with (
        (output / f"{label}.mcap").open("xb") as file,
        SqliteWriter(output / f"{label}_sqlite", version=9) as sqlite,
    ):
        mcap = McapWriter(file, compression=CompressionType.ZSTD)
        mcap.start(profile="ros2", library="RosLens bag diagnostics fixture")
        available = {
            "/localization": pose_type,
            "/tf": tf_type,
            "/tf_static": tf_type,
            "/clock": clock_type,
            "/payload": string_type,
        }
        if not fault:
            available["/required"] = string_type
        channels = {}
        schemas = {}
        for topic, typename in available.items():
            if typename not in schemas:
                definition, _ = store.generate_msgdef(typename)
                schemas[typename] = mcap.register_schema(
                    typename, "ros2msg", definition.encode()
                )
            channels[topic] = (
                mcap.register_channel(topic, "cdr", schemas[typename]),
                sqlite.add_connection(topic, typename, typestore=store),
            )

        def write(topic: str, stamp: int, payload: object) -> None:
            data = store.serialize_cdr(payload, available[topic])
            mcap_channel, sqlite_channel = channels[topic]
            mcap.add_message(mcap_channel, stamp, bytes(data), stamp)
            sqlite.write(sqlite_channel, stamp, data)

        for index in range(25):
            stamp = BASE + index * (SECOND // 10)
            header_stamp = time(*divmod(stamp, SECOND))
            location = (20.0 if fault and index >= 3 else 0.0) + index * 0.05
            covariance = zeros(36, dtype="f8")
            covariance[0] = 10.0 if fault and index >= 2 else 0.01
            localization = store.types[pose_type](
                header(header_stamp, "map"),
                pose_covariance(
                    pose(point(location, 0.0, 0.0), orientation), covariance
                ),
            )
            write("/localization", stamp, localization)
            if not fault or index <= 4:
                parent = "alternate" if fault and index >= 4 else "base_link"
                dynamic = store.types[tf_type](
                    [
                        stamped_transform(
                            header(header_stamp, parent), "laser", transform
                        )
                    ]
                )
                write("/tf", stamp, dynamic)
            if index == 0:
                static = store.types[tf_type](
                    [
                        stamped_transform(
                            header(header_stamp, "base_link"), "camera", transform
                        )
                    ]
                )
                write("/tf_static", stamp, static)
            sim_stamp = (index - (5 if fault and index >= 5 else 0)) * (SECOND // 10)
            write(
                "/clock",
                stamp,
                store.types[clock_type](time(*divmod(sim_stamp, SECOND))),
            )
            write(
                "/payload", stamp, string("x" * (1024 if fault and index == 10 else 8))
            )
            if not fault:
                write("/required", stamp, string("present"))
        mcap.finish()


def generate_transform_parent_recording(output: Path, *, fault: bool) -> None:
    """Record static and dynamic TF parent assignments in several namespaces."""
    label = "tf_parents_fault" if fault else "tf_parents_healthy"
    store = get_typestore(Stores.ROS2_JAZZY)
    typename = "tf2_msgs/msg/TFMessage"
    time = store.types["builtin_interfaces/msg/Time"]
    header = store.types["std_msgs/msg/Header"]
    translation = store.types["geometry_msgs/msg/Vector3"](0.0, 0.0, 0.0)
    rotation = store.types["geometry_msgs/msg/Quaternion"](0.0, 0.0, 0.0, 1.0)
    transform = store.types["geometry_msgs/msg/Transform"](translation, rotation)
    stamped_transform = store.types["geometry_msgs/msg/TransformStamped"]
    dynamic_parent = "odom" if fault else "base_link"
    entries = (
        ("/robot/tf_static", 37, "base_link"),
        ("/other/tf", 38, "independent_base"),
        ("/late/tf", 50, "odom"),
        ("/late/tf_static", 51, "base_link"),
        ("/robot/tf", SECOND // 10 + 39, dynamic_parent),
        ("/simultaneous/tf", SECOND // 5 + 40, dynamic_parent),
        ("/simultaneous/tf_static", SECOND // 5 + 40, "base_link"),
    )
    with (
        (output / f"{label}.mcap").open("xb") as file,
        SqliteWriter(output / f"{label}_sqlite", version=9) as sqlite,
    ):
        mcap = McapWriter(file, compression=CompressionType.ZSTD)
        mcap.start(profile="ros2", library="RosLens bag diagnostics fixture")
        definition, _ = store.generate_msgdef(typename)
        schema = mcap.register_schema(typename, "ros2msg", definition.encode())
        for topic, offset, parent in entries:
            mcap_channel = mcap.register_channel(topic, "cdr", schema)
            sqlite_channel = sqlite.add_connection(topic, typename, typestore=store)
            log_ns = BASE + offset
            stamp = (
                time(0, 0)
                if topic.endswith("/tf_static")
                else time(*divmod(log_ns, SECOND))
            )
            data = store.serialize_cdr(
                store.types[typename](
                    [stamped_transform(header(stamp, parent), "camera", transform)]
                ),
                typename,
            )
            mcap.add_message(mcap_channel, log_ns, bytes(data), log_ns)
            sqlite.write(sqlite_channel, log_ns, data)
        mcap.finish()


def generate_rosout_recording(output: Path) -> None:
    """Include recorded errors, lower severities and non-rosout controls."""
    store = get_typestore(Stores.ROS2_JAZZY)
    log_type = "rcl_interfaces/msg/Log"
    log = store.types[log_type]
    timestamp = store.types["builtin_interfaces/msg/Time"]
    scalar = store.types[FLOAT]
    with (
        (output / "rosout.mcap").open("xb") as file,
        SqliteWriter(output / "rosout_sqlite", version=9) as sqlite,
    ):
        mcap = McapWriter(file, compression=CompressionType.ZSTD)
        mcap.start(profile="ros2", library="RosLens bag diagnostics fixture")
        channels = {}
        for topic, typename in (
            ("/heartbeat", FLOAT),
            ("/rosout", log_type),
            ("/system/log", log_type),
        ):
            definition, _ = store.generate_msgdef(typename)
            schema = mcap.register_schema(typename, "ros2msg", definition.encode())
            channels[topic] = (
                mcap.register_channel(topic, "cdr", schema),
                sqlite.add_connection(topic, typename, typestore=store),
            )

        def write(topic: str, offset: int, payload: bytes | memoryview) -> None:
            mcap_channel, sqlite_channel = channels[topic]
            stamp = BASE + offset
            mcap.add_message(mcap_channel, stamp, bytes(payload), stamp)
            sqlite.write(sqlite_channel, stamp, payload)

        write("/heartbeat", 0, store.serialize_cdr(scalar(1.0), FLOAT))
        for topic, offset, level, message in (
            ("/rosout", 11, 20, "Controller ready"),
            ("/rosout", 31, 30, "Controller is late"),
            ("/rosout", SECOND + 37, 40, "Lost motor feedback <drive>"),
            ("/rosout", SECOND + 37, 40, "Failed status update"),
            ("/system/log", SECOND + 38, 50, "Unrelated stream"),
            ("/rosout", 2 * SECOND + 38, 50, "Controller stopped"),
        ):
            header_stamp = timestamp(*divmod(BASE + offset - 1, SECOND))
            entry = log(header_stamp, level, "drive.controller", message, "", "", 0)
            write(topic, offset, store.serialize_cdr(entry, log_type))
        write("/rosout", SECOND + 39, b"\x00")
        mcap.finish()


def generate_flatline_recording(output: Path, *, fault: bool) -> None:
    """Record a flat interval and a continuously changing large integer control."""
    label = "flatline_fault" if fault else "flatline_healthy"
    store = get_typestore(Stores.ROS2_JAZZY)
    typename = "std_msgs/msg/UInt64"
    value_type = store.types[typename]
    with (
        (output / f"{label}.mcap").open("xb") as file,
        SqliteWriter(output / f"{label}_sqlite", version=9) as sqlite,
    ):
        mcap = McapWriter(file, compression=CompressionType.ZSTD)
        mcap.start(profile="ros2", library="RosLens bag diagnostics fixture")
        schema = mcap.register_schema(typename, "ros2msg", b"uint64 data\n")
        mcap_channel = mcap.register_channel("/sequence", "cdr", schema)
        sqlite_channel = sqlite.add_connection("/sequence", typename, typestore=store)
        for index in range(16):
            value = 2**60 + (4 if fault and 4 <= index <= 10 else index)
            stamp = BASE + 17 + index * SECOND
            payload = store.serialize_cdr(value_type(value), typename)
            mcap.add_message(mcap_channel, stamp, bytes(payload), stamp)
            sqlite.write(sqlite_channel, stamp, payload)
        mcap.finish()


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    generate(parser.parse_args().output)
