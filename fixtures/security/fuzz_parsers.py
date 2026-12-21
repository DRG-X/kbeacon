"""Seeded malformed-input smoke test for local document and metadata parsers."""

import argparse
import json
import random
from collections import Counter
from pathlib import Path
from tempfile import TemporaryDirectory
from xml.parsers.expat import ExpatError

from lens_bags.reader import BagError, open_source
from lens_core.models import Snapshot
from lens_core.rules.rule_files import load_custom_rules
from lens_workspace._launch_frontend import read_frontend_launch
from lens_workspace.scaffold_intent import parse_scaffold_intent
from yaml import YAMLError

ROOT = Path(__file__).resolve().parents[2]
SNAPSHOT = ROOT / "fixtures/snapshots/jazzy-fastrtps-healthy.json"
RULE = b"""version: 1
id: CUSTOM-CHATTER
title: Low chatter rate
severity: warning
metric: topic_rate_hz
topic: /chatter
compare: below
limit: 5
check: Inspect the chatter publisher.
"""
PROMPT = (
    b"Create a Python node called status_probe in /lab with a 250 ms heartbeat period."
)
BAG_METADATA = b"""rosbag2_bagfile_information:
  version: 9
  storage_identifier: mcap
  relative_file_paths: [run_0.mcap]
  compression_mode: none
  ros_distro: jazzy
"""


def mutate(generator: random.Random, seed: bytes) -> bytes:
    data = bytearray(seed)
    for _ in range(generator.randint(1, 8)):
        offset = generator.randrange(len(data) + 1)
        size = generator.randint(1, 8)
        replacement = generator.randbytes(size)
        action = generator.randrange(3)
        if action == 0:
            data[offset:offset] = replacement
        elif action == 1:
            del data[offset : offset + size]
        else:
            data[offset : offset + size] = replacement
    return bytes(data)


def run(seed: int, count: int) -> dict:
    generator = random.Random(seed)
    summary = {}
    with TemporaryDirectory(prefix="roslens-parser-smoke-") as root:
        rule_path = Path(root) / "rule.yaml"
        bag = Path(root) / "recording"
        bag.mkdir()
        (bag / "run_0.mcap").touch()
        metadata = bag / "metadata.yaml"

        def parse_rule(data: bytes):
            rule_path.write_bytes(data)
            return load_custom_rules([rule_path])

        def parse_bag_metadata(data: bytes):
            metadata.write_bytes(data)
            return open_source(bag)

        parsers = (
            (
                "snapshot_json",
                SNAPSHOT.read_bytes(),
                Snapshot.model_validate_json,
                (ValueError,),
            ),
            ("threshold_yaml", RULE, parse_rule, (ValueError,)),
            (
                "scaffold_intent",
                PROMPT,
                lambda data: parse_scaffold_intent(data.decode()),
                (ValueError,),
            ),
            (
                "ros_launch_xml",
                (ROOT / "fixtures/ws_launch_xml/launch/talker.launch.xml").read_bytes(),
                lambda data: read_frontend_launch(data, xml=True),
                (ValueError, ExpatError),
            ),
            (
                "ros_launch_yaml",
                (
                    ROOT / "fixtures/ws_launch_yaml/launch/talker.launch.yaml"
                ).read_bytes(),
                lambda data: read_frontend_launch(data, xml=False),
                (ValueError, YAMLError),
            ),
            ("bag_metadata", BAG_METADATA, parse_bag_metadata, (BagError,)),
        )
        for name, original, parse, expected_errors in parsers:
            assert parse(original), name
            results: Counter[str] = Counter()
            for _ in range(count):
                try:
                    parse(mutate(generator, original))
                except expected_errors:
                    results["rejected"] += 1
                else:
                    results["accepted"] += 1
            if not results["rejected"]:
                raise AssertionError(f"{name} did not reject any malformed cases")
            summary[name] = dict(results)
    return {"seed": seed, "cases_per_parser": count, "results": summary}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--seed", type=int, default=2887)
    parser.add_argument("--count", type=int, default=256)
    args = parser.parse_args()
    if not 1 <= args.count <= 2048:
        parser.error("Choose at most 2048 cases per parser")
    print(json.dumps(run(args.seed, args.count), indent=2))


if __name__ == "__main__":
    main()
