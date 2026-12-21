"""Convert an Ubuntu image's installed dpkg inventory into CycloneDX JSON."""

import argparse
import json
import sys
from collections.abc import Iterable
from pathlib import Path
from urllib.parse import quote, urlencode


def inventory(lines: Iterable[str], *, image: str, revision: str) -> dict:
    components = {}
    for line in lines:
        package, version, architecture, status = line.rstrip("\n").split("\t")
        if status != "installed":
            continue
        if not package or not version or not architecture:
            raise ValueError("The image inventory contains a missing package field")
        qualifiers = urlencode({"arch": architecture, "distro": "ubuntu-24.04"})
        purl = (
            f"pkg:deb/ubuntu/{quote(package, safe='')}@{quote(version, safe='')}"
            f"?{qualifiers}"
        )
        if purl in components:
            raise ValueError(
                f"Duplicate installed package in image inventory: {package}"
            )
        components[purl] = {
            "type": "library",
            "bom-ref": purl,
            "name": package,
            "version": version,
            "purl": purl,
        }
    if not components:
        raise ValueError("No installed packages found in the image inventory")
    return {
        "bomFormat": "CycloneDX",
        "specVersion": "1.5",
        "version": 1,
        "metadata": {
            "component": {"type": "container", "name": image, "version": revision}
        },
        "components": [components[purl] for purl in sorted(components)],
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--image", required=True)
    parser.add_argument("--revision", required=True)
    parser.add_argument("--out", required=True, type=Path)
    args = parser.parse_args()
    document = inventory(sys.stdin, image=args.image, revision=args.revision)
    with args.out.open("x", encoding="utf-8") as output:
        json.dump(document, output, indent=2)
        output.write("\n")


if __name__ == "__main__":
    main()
