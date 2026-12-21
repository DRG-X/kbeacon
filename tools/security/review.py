"""Classify exact reviewed fixture matches. Never echo scanner content."""

import hashlib
import json
import sys
from pathlib import Path


def approved(result, known):
    data = result["SourceMetadata"]["Data"]
    path = (data.get("Git") or data["Filesystem"])["file"]
    digest = hashlib.sha256(result["Raw"].encode()).hexdigest()
    return not result["Verified"] and digest in known.get(path, {}).get(
        result["DetectorName"], []
    )


if __name__ == "__main__":
    known = json.loads(Path(__file__).with_name("fixture-matches.json").read_bytes())
    for line in sys.stdin:
        if not approved(json.loads(line), known):
            sys.exit("Unreviewed scanner finding")
