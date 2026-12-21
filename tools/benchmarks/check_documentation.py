"""Check the optional local documentation index with network access disabled."""

import argparse
import socket
from unittest.mock import patch
from urllib.request import urlopen

from lens_server.documentation import SOURCES, search
from lens_server.knowledge import rule_references

QUERIES = {
    "nodes": "About-Nodes",
    "QoS reliability": "About-Quality-of-Service-Settings",
    "tf2": "About-Tf2",
    "launch": "About-Launch",
    "lifecycle": "Managed-Nodes",
    "composition": "About-Composition",
    "tracing": "ROS2-Tracing-Trace-and-Analyze",
    "migrating cpp packages": "Migrating-CPP-Packages",
}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--verify-urls",
        action="store_true",
        help="also request the rendered pages from docs.ros.org after offline checks",
    )
    args = parser.parse_args()
    urls = []
    with patch.object(socket, "socket", side_effect=AssertionError("Network access")):
        for distro, manifest in SOURCES.items():
            [release] = [
                path.split("/")[-1][:-4]
                for path in manifest["files"]
                if path.startswith("source/Releases/Release-")
            ]
            checks = {**QUERIES, f"release {distro}": release}
            for query, name in checks.items():
                results = search(query, distro)
                if not results:
                    raise SystemExit(
                        f"No {distro} result for {query}. Run make kb-refresh first."
                    )
                top = results[0]
                assert top.url.startswith(f"https://docs.ros.org/en/{distro}/")
                assert top.url.endswith(f"/{name}.html"), (distro, query, top.url)
                urls.append(top.url)
                assert top.excerpt and "CC BY 4.0" in top.attribution
            [citation] = rule_references("QOS-001", distro)
            assert citation.url.endswith("/About-Quality-of-Service-Settings.html")
            assert "reliability" in citation.excerpt.casefold()
            print(
                f"{distro} passed {len(checks)} retrieval checks and the QOS-001 citation"
            )

    if args.verify_urls:
        errors = []
        for url in urls:
            try:
                with urlopen(url, timeout=10) as response:
                    if response.status != 200 or response.url != url:
                        errors.append(
                            f"{url} returned {response.status} at {response.url}"
                        )
            except OSError as exc:
                errors.append(f"{url} failed. {exc}")
        if errors:
            raise SystemExit("\n".join(errors))
        print(f"All {len(urls)} official documentation URLs responded with HTTP 200.")


if __name__ == "__main__":
    main()
