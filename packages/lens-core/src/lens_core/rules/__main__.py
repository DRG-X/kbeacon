"""Evaluate a recorded ROS graph snapshot."""

import argparse
from pathlib import Path

from pydantic import TypeAdapter, ValidationError

from lens_core.models import Finding, Snapshot
from lens_core.rules import evaluate_snapshot


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "snapshot", type=Path, help="path to the recorded Snapshot JSON"
    )
    args = parser.parse_args()
    try:
        snapshot = Snapshot.model_validate_json(args.snapshot.read_bytes())
    except (OSError, ValidationError) as exc:
        parser.error(str(exc))
    print(
        TypeAdapter(list[Finding])
        .dump_json(evaluate_snapshot(snapshot), indent=2)
        .decode()
    )


if __name__ == "__main__":
    main()
