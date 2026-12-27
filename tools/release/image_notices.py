"""Collect candidate dpkg notices offline, then assemble a private review ZIP."""

import argparse
import base64
import hashlib
import io
import json
import re
import subprocess
import sys
import time
import urllib.error
import urllib.request
import zipfile
from pathlib import Path

LIMIT = 8 * 1024 * 1024


def capture():
    def read(path):
        resolved = path.resolve(strict=True)
        if not resolved.is_relative_to("/usr/share") or not resolved.is_file():
            raise ValueError(f"Unexpected document path: {path}")
        with resolved.open("rb") as stream:
            data = stream.read(LIMIT + 1)
        if not data or len(data) > LIMIT:
            raise ValueError(f"Invalid document size: {path}")
        return base64.b64encode(data).decode("ascii")

    fields = [
        "Package",
        "Version",
        "Architecture",
        "db:Status-Status",
        "source:Package",
        "source:Version",
    ]
    fmt = "\t".join("${" + key + "}" for key in fields) + "\n"
    rows = subprocess.check_output(
        ["/usr/bin/dpkg-query", "-W", "-f=" + fmt], text=True
    )
    packages = []
    for row in rows.splitlines():
        name, version, arch, status, source, source_version = row.split("\t")
        if status != "installed":
            continue
        path = Path("/usr/share/doc") / name / "copyright"
        packages.append(
            dict(
                name=name,
                version=version,
                architecture=arch,
                source=source,
                source_version=source_version,
                copyright=read(path) if path.exists() else None,
            )
        )
    common = {p.name: read(p) for p in Path("/usr/share/common-licenses").iterdir()}
    return {"packages": packages, "common": common}


def sources(packages):
    """One immutable retrieval per digest, including shared Apache license bytes."""
    urls = {}
    for p in packages:
        release = p.get("upstream_release")
        if not release:
            continue
        repo = release["repository"].removeprefix("https://github.com/")
        if not re.fullmatch(
            r"(colcon/colcon-[a-z-]+|dirk-thomas/vcstool|ros-infrastructure/rospkg)",
            repo,
        ) or not re.fullmatch("[0-9a-f]{40}", release["commit"]):
            raise ValueError("Unrecognized notice source")
        base = f"https://raw.githubusercontent.com/{repo}/{release['commit']}/"
        for path, digest in release["notices"].items():
            if path != "LICENSE":
                raise ValueError("Unexpected license path")
            urls.setdefault(digest, base + path)
        for m in p.get("license_header_members", []):
            path = m["path"].partition("/")[2]
            if not re.fullmatch(r"src/rospkg/[a-z_]+\.py", path):
                raise ValueError("Unexpected rospkg module path")
            urls[m["sha256"]] = base + path
    return urls


def verified(data, digest):
    if not data or len(data) > LIMIT or hashlib.sha256(data).hexdigest() != digest:
        raise ValueError(f"Missing or mismatched notice bytes for {digest}")
    return data


def header(data, digest, copyright):
    lines = []
    for line in verified(data, digest).splitlines(keepends=True):
        if not line.startswith(b"#"):
            break
        lines.append(line)
        if line.strip() == b"# POSSIBILITY OF SUCH DAMAGE.":
            notice = b"".join(lines)
            if copyright.encode() in notice:
                return notice
            break
    raise ValueError("Incomplete rospkg license or mismatched copyright")


def bundle(captured, sbom, manifest, read):
    from os_sbom import inventory

    packages = sorted(
        captured["packages"], key=lambda p: (p["name"], p["architecture"])
    )
    image = sbom["metadata"]["component"]
    expected = inventory(
        (
            f"{p['name']}\t{p['version']}\t{p['architecture']}\tinstalled"
            for p in packages
        ),
        image=image["name"],
        revision=image["version"],
    )
    if expected != sbom:
        raise ValueError("Captured package identities differ from the image inventory")

    def key(p):
        return p["name"], p["version"], p["architecture"]

    missing = manifest["missing_copyright_file_packages"]
    exceptions = {key(p): p for p in missing}
    absent = {key(p) for p in packages if p["copyright"] is None}
    if len(missing) != len(exceptions) or absent != exceptions.keys():
        unreviewed = sorted(absent - exceptions.keys())
        unmatched = sorted(exceptions.keys() - absent)
        raise ValueError(
            "Image copyright gaps differ from reviewed evidence. "
            f"Unreviewed: {unreviewed}. Unmatched: {unmatched}."
        )
    coverage = {
        "installed_packages": len(packages),
        "conventional_copyright_files": len(packages) - len(absent),
        "supplemented_packages": len(absent),
    }

    urls = sources(missing)
    fetched = {}

    def retrieve(digest):
        if digest not in urls:
            raise ValueError(f"No immutable source for {digest}")
        if digest not in fetched:
            fetched[digest] = verified(read(urls[digest]), digest)
        return fetched[digest]

    blobs = {}

    def store(data):
        if not data or len(data) > LIMIT:
            raise ValueError("Invalid notice size")
        path = "notices/" + hashlib.sha256(data).hexdigest() + ".txt"
        blobs[path] = data
        return path

    records = []
    for p in packages:
        record = dict(p)
        installed = record.pop("copyright")
        if not p["source"] or not p["source_version"]:
            raise ValueError("Missing source package identity")
        if installed is not None:
            paths = [store(base64.b64decode(installed, validate=True))]
        else:
            evidence = exceptions[key(p)]
            hashes = list(
                evidence.get("upstream_release", {}).get("notices", {}).values()
            )
            hashes.extend(m["sha256"] for m in evidence.get("notice_members", []))
            paths = [store(retrieve(h)) for h in hashes]
            for member in evidence.get("license_header_members", []):
                digest = member["sha256"]
                paths.append(
                    store(header(retrieve(digest), digest, member["copyright"]))
                )
            if not paths:
                raise ValueError(f"No license evidence for {p['name']}")
        records.append(dict(record, notices=sorted(set(paths))))
    common = {
        k: store(base64.b64decode(v, validate=True))
        for k, v in captured["common"].items()
    }
    index = dict(
        image=image,
        packages=records,
        common=common,
        upstream=urls,
        notice_coverage=coverage,
        corresponding_source_review="pending",
    )
    output = io.BytesIO()
    with zipfile.ZipFile(output, "w") as archive:
        for path, data in [("index.json", index), ("evidence.json", manifest)]:
            archive.writestr(
                zipfile.ZipInfo(path), json.dumps(data, sort_keys=True, indent=2) + "\n"
            )
        for path in sorted(blobs):
            archive.writestr(
                zipfile.ZipInfo(path), blobs[path], compress_type=zipfile.ZIP_DEFLATED
            )
    return output.getvalue()


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None


def download(url):
    opener = urllib.request.build_opener(NoRedirect)
    for attempt in range(3):
        try:
            with opener.open(url, timeout=30) as response:
                return response.read(LIMIT + 1)
        except urllib.error.HTTPError as error:
            if attempt == 2 or error.code not in {429, 500, 502, 503, 504}:
                raise
            error.close()
        except TimeoutError:
            if attempt == 2:
                raise
        time.sleep(2**attempt)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="action", required=True)
    commands.add_parser("capture")
    assemble = commands.add_parser("assemble")
    assemble.add_argument("--fetch", action="store_true", required=True)
    assemble.add_argument("--sbom", type=Path, required=True)
    assemble.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    if args.action == "capture":
        json.dump(capture(), sys.stdout)
        return
    manifest = json.loads(
        (
            Path(__file__).resolve().parents[2] / "docs/image-notice-evidence.json"
        ).read_bytes()
    )
    data = bundle(
        json.load(sys.stdin), json.loads(args.sbom.read_bytes()), manifest, download
    )
    with args.out.open("xb") as stream:
        stream.write(data)
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        coverage = json.loads(archive.read("index.json"))["notice_coverage"]
    print(
        f"Verified {coverage['installed_packages']} packages, "
        f"{coverage['conventional_copyright_files']} installed notices, "
        f"{coverage['supplemented_packages']} supplements, "
        f"ZIP SHA256 {hashlib.sha256(data).hexdigest()}"
    )


if __name__ == "__main__":
    main()
