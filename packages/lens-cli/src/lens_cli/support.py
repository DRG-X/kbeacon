"""Create a local support archive from allowlisted diagnostics."""

import gzip
import json
import os
import platform
import re
import sys
import tarfile
from collections import Counter
from importlib.metadata import version
from io import BytesIO
from pathlib import Path
from tempfile import NamedTemporaryFile

from lens_core.rules import evaluate_snapshot

from lens_cli.connection import load_snapshot

_DISTROS = {"humble", "jazzy", "kilted", "lyrical", "rolling"}
_MIDDLEWARE = {
    "rmw_fastrtps_cpp",
    "rmw_fastrtps_dynamic_cpp",
    "rmw_cyclonedds_cpp",
    "rmw_zenoh_cpp",
}
_SYSTEMS = {"Linux", "Darwin", "Windows"}
_ARCHITECTURES = {"x86_64", "aarch64", "arm64", "AMD64"}
_RULE = re.compile(r"(?:GRAPH|TIME|QOS|TF|PERF|LOG)-[0-9]{3}")


def support_bundle(output: Path, snapshot_path: Path | None = None) -> None:
    manifest = {
        "version": 1,
        "roslens": version("roslens"),
        "python": ".".join(str(part) for part in sys.version_info[:2]),
        "platform": platform.system() if platform.system() in _SYSTEMS else "other",
        "architecture": platform.machine()
        if platform.machine() in _ARCHITECTURES
        else "other",
    }
    if snapshot_path is not None:
        snapshot = load_snapshot(snapshot_path)
        counts = Counter(
            (finding.rule_id, finding.severity)
            for finding in evaluate_snapshot(snapshot)
            if _RULE.fullmatch(finding.rule_id)
        )
        manifest["snapshot"] = {
            "distro": snapshot.ros_distro
            if snapshot.ros_distro in _DISTROS
            else "other",
            "rmw": snapshot.rmw if snapshot.rmw in _MIDDLEWARE else "other",
            "nodes": len(snapshot.nodes),
            "topics": len(snapshot.topics),
            "findings": [
                {"rule": rule, "severity": severity, "count": count}
                for (rule, severity), count in sorted(counts.items())
            ],
        }
    data = (json.dumps(manifest, indent=2, sort_keys=True) + "\n").encode()
    entries = {
        "manifest.json": data,
        "README.txt": b"RosLens local support bundle. Review before sharing.\n",
    }
    with NamedTemporaryFile(
        dir=output.parent, prefix=".roslens-support-", delete=False
    ) as temp:
        try:
            with gzip.GzipFile(
                filename="", fileobj=temp, mode="wb", mtime=0
            ) as compressed:
                with tarfile.open(fileobj=compressed, mode="w") as archive:
                    for name, contents in entries.items():
                        info = tarfile.TarInfo(name)
                        info.size = len(contents)
                        info.mode = 0o600
                        archive.addfile(info, BytesIO(contents))
            temp.flush()
            temp.close()
            os.link(temp.name, output)
        finally:
            Path(temp.name).unlink()
