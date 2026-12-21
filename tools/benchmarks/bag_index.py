"""Measure the normal CLI against a freshly generated, uncompressed ROS 2 MCAP."""

import argparse
import json
import platform
import resource
import struct
import subprocess
import sys
import time
from pathlib import Path
from tempfile import TemporaryDirectory

from mcap.writer import CompressionType, Writer

DEFAULT_BYTES = 10_000_000_000
PAYLOAD_BYTES = 1024 * 1024
TOPIC_COUNT = 8


def generate(path: Path, minimum_bytes: int) -> int:
    payload = struct.pack("<HHI", 1, 0, PAYLOAD_BYTES) + bytes(PAYLOAD_BYTES)
    count = (minimum_bytes + len(payload) - 1) // len(payload)
    with path.open("xb") as stream:
        writer = Writer(
            stream, chunk_size=8 * PAYLOAD_BYTES, compression=CompressionType.NONE
        )
        writer.start(profile="ros2", library="RosLens index benchmark fixture")
        schema = writer.register_schema(
            "benchmark_fixture/msg/Payload", "ros2msg", b"uint8[] data\n"
        )
        channels = [
            writer.register_channel(f"/payload_{index}", "cdr", schema)
            for index in range(TOPIC_COUNT)
        ]
        for index in range(count):
            timestamp_ns = 1_700_000_000_000_000_000 + index * 5_000_000
            writer.add_message(
                channels[index % TOPIC_COUNT],
                timestamp_ns,
                payload,
                timestamp_ns - 10_000,
            )
        writer.finish()
    return count


def measure(directory: Path, minimum_bytes: int) -> dict:
    bag = directory / "payloads.mcap"
    messages = generate(bag, minimum_bytes)
    size = bag.stat().st_size
    if size < minimum_bytes:
        raise RuntimeError("The generated recording did not reach the requested size")
    started = time.monotonic()
    result = subprocess.run(
        [
            sys.executable,
            "-m",
            "lens_cli.main",
            "bag",
            "summary",
            str(bag),
            "--cache",
            str(directory / "index"),
        ],
        check=True,
        stdout=subprocess.PIPE,
    )
    elapsed = time.monotonic() - started
    summary = json.loads(result.stdout)
    if sum(topic["count"] for topic in summary["topics"]) != messages:
        raise RuntimeError("The index did not report all fixture messages")
    rss = resource.getrusage(resource.RUSAGE_CHILDREN).ru_maxrss
    return {
        "bag_bytes": size,
        "messages": messages,
        "topics": len(summary["topics"]),
        "fresh_index_seconds": round(elapsed, 3),
        "peak_child_rss_bytes": rss if sys.platform == "darwin" else rss * 1024,
        "environment": platform.platform(),
        "python": platform.python_version(),
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--scratch", type=Path, required=True)
    parser.add_argument("--minimum-bytes", type=int, default=DEFAULT_BYTES)
    args = parser.parse_args()
    if args.minimum_bytes < 1:
        parser.error("--minimum-bytes must be positive")
    with TemporaryDirectory(prefix="roslens-bag-index-", dir=args.scratch) as directory:
        print(json.dumps(measure(Path(directory), args.minimum_bytes), indent=2))


if __name__ == "__main__":
    main()
