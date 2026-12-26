"""Create the beta release notes and record the inputs used by the build."""

import json
import re
import sys
from pathlib import Path


def notes(changelog: str, version: str) -> str:
    if version != "0.1.0":
        raise ValueError("Review release scope before changing the beta version")
    parts = re.split(r"^## +", changelog, flags=re.M)[1:]
    entry = next((p for p in parts if p.splitlines()[0].strip("[]") == version), None)
    if entry is None:
        entry = next((p for p in parts if p.startswith("Unreleased\n")), "")
    body = entry.partition("\n")[2].strip()
    if not body:
        raise ValueError("Missing changelog entry")
    return (
        f"# KBeacon {version} beta\n\n{body}\n\n"
        "Review docs/KNOWN_LIMITS.md before live use. KBeacon is a development "
        "and diagnostics tool. It is not a safety-critical monitor and never "
        "actuates the robot.\n"
    )


if __name__ == "__main__":
    out = Path(sys.argv[1])
    version = json.loads(Path("packages/lens-vscode/package.json").read_bytes())[
        "version"
    ]
    wheels = list((out / "wheels").glob("*.whl"))
    if len(wheels) != 7 or any(p.name.split("-")[1] != version for p in wheels):
        sys.exit("Beta wheel and extension versions must agree")
    (out / "RELEASE.md").write_text(
        notes(Path("CHANGELOG.md").read_text(encoding="utf8"), version), encoding="utf8"
    )
    (out / "install.sh").write_bytes(Path("install.sh").read_bytes())
