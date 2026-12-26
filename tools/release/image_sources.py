"""Build or recheck a local mirror for every dpkg source in the image notices."""

import argparse
import gzip
import hashlib
import io
import json
import lzma
import re
import subprocess
import tempfile
import urllib.error
import urllib.request
import zipfile
from pathlib import Path

from image_notices import NoRedirect

ARCHIVES = {
    "ubuntu": "https://archive.ubuntu.com/ubuntu/",
    "ros": "https://packages.ros.org/ros2/ubuntu/",
}


def sha(data):
    return hashlib.sha256(data).hexdigest()


def notice_index(data):
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        index = json.loads(z.read("index.json"))
        if not index["packages"] or not index["common"]:
            raise ValueError("Empty image notices")
        paths = set(index["common"].values())
        seen = set()
        for p in index["packages"]:
            identity = p["name"], p["architecture"]
            if identity in seen or not all(
                p[k] for k in ("version", "source", "source_version", "notices")
            ):
                raise ValueError("Missing or duplicate package records")
            seen.add(identity)
            paths.update(p["notices"])
        for path in paths:
            if path not in z.namelist() or path != f"notices/{sha(z.read(path))}.txt":
                raise ValueError("Invalid notice contents")
        return index


def records(lines):
    """Read Debian control paragraphs without loading a whole Sources archive."""
    key = None
    row = {}
    for line in lines:
        if not line.strip():
            if row:
                yield row
            row = {}
        elif line[:1].isspace():
            if key not in row:
                raise ValueError("Unexpected continuation")
            row[key] += "\n" + line.strip()
        else:
            key, value = line.split(":", 1)
            if key in row:
                raise ValueError(f"Duplicate control field {key}")
            row[key] = value.strip()
    if row:
        yield row


def checksums(field, *, allow_empty=False):
    result = {}
    for line in field.strip().splitlines():
        digest, size, name = line.split()
        if (
            name in result
            or not re.fullmatch(r"[0-9a-f]{64}", digest)
            or int(size) < (0 if allow_empty else 1)
        ):
            raise ValueError(f"Invalid SHA-256 record for {name}")
        result[name] = {"sha256": digest, "bytes": int(size)}
    return result


def validate_index(path, release, member):
    expected = checksums(
        next(records(io.StringIO(release))).get("SHA256", ""), allow_empty=True
    ).get(member)
    if expected != {"bytes": path.stat().st_size, "sha256": sha(path.read_bytes())}:
        raise ValueError(f"Source index differs from signed metadata: {path}")


def signed_release(path, keyring, fingerprint):
    # Parse only GPG's verified plaintext. Never treat filenames from an unsigned
    # preamble or a trailing document as part of the archive's statement.
    with tempfile.TemporaryDirectory() as home:
        verify = subprocess.run(
            [
                "gpg",
                "--no-options",
                "--batch",
                "--homedir",
                home,
                "--no-default-keyring",
                "--no-auto-key-retrieve",
                "--keyring",
                str(keyring.resolve(strict=True)),
                "--status-fd",
                "2",
                "--decrypt",
                str(path),
            ],
            check=True,
            capture_output=True,
        )
    signers = re.findall(
        rb"^\[GNUPG:\] VALIDSIG ([0-9A-F]+) ", verify.stderr, re.MULTILINE
    )
    if signers != [fingerprint.encode()]:
        raise ValueError(f"Wrong signer for {path}")
    return verify.stdout.decode()


def indexes(root, keyrings, evidence):
    for release in sorted(root.glob("*/InRelease")):
        suite = release.parent.name
        if suite == "ros":
            repo, metadata, opener = "ros", evidence["ros_repository"], gzip.open
        elif re.fullmatch(r"noble(?:-updates|-security)?(?:-\d{8}T\d{6}Z)?", suite):
            repo, metadata, opener = (
                "ubuntu",
                evidence["ubuntu_repositories"][0],
                lzma.open,
            )
        else:
            raise ValueError(f"Unexpected repository directory {suite}")
        plaintext = signed_release(
            release, keyrings / (repo + ".gpg"), metadata["key_fingerprint"]
        )
        for path in sorted(release.parent.glob("*/source/Sources.*")):
            member = path.relative_to(release.parent).as_posix()
            validate_index(path, plaintext, member)
            with opener(path, "rt", encoding="utf-8") as stream:
                yield suite, stream


def plan(index, streams):
    required = {(p["source"], p["source_version"]) for p in index["packages"]}
    files = {}
    selected = {}
    for suite, stream in streams:
        repo = "ros" if suite == "ros" else "ubuntu"
        for row in records(stream):
            key = row["Package"], row["Version"]
            if key not in required:
                continue
            folder = row["Directory"]
            if not re.fullmatch(
                r"pool/(?:main|universe)/[a-z0-9]+/[a-z0-9][a-z0-9+.-]*", folder
            ):
                raise ValueError(f"Unexpected source directory {folder}")
            items = checksums(row.get("Checksums-Sha256", ""))
            if sum(name.endswith(".dsc") for name in items) != 1 or not any(
                ".tar." in name for name in items
            ):
                raise ValueError(f"Incomplete source package {key}")
            paths = []
            for name, record in items.items():
                if not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9.+_~-]*", name):
                    raise ValueError(f"Invalid archive name {name}")
                path = f"{repo}/{folder}/{name}"
                if files.setdefault(path, record) != record:
                    raise ValueError(f"Conflicting checksum for {path}")
                paths.append(path)
            if selected.setdefault(key, sorted(paths)) != sorted(paths):
                raise ValueError(f"Ambiguous archives for {key}")
    return {
        "image": index["image"],
        "packages": [
            dict(p, archives=selected.get((p["source"], p["source_version"]), []))
            for p in index["packages"]
        ],
        "files": files,
        "missing": [list(key) for key in sorted(required - selected.keys())],
    }


def transfer(stream, record, output=None):
    digest = hashlib.sha256()
    left = record["bytes"]
    while data := stream.read(min(1024 * 1024, left + 1)):
        left -= len(data)
        if left < 0:
            raise ValueError("Oversized source file")
        digest.update(data)
        if output is not None:
            output.write(data)
    if left or digest.hexdigest() != record["sha256"]:
        raise ValueError("Source size or digest mismatch")


def check(report, root, fetch=None):
    if report["missing"]:
        raise ValueError(f"Sources missing for {report['missing']}")
    for relative, record in sorted(report["files"].items()):
        target = root / relative
        if target.resolve() != root.resolve() / relative:
            raise ValueError(f"Symlink in source path {relative}")
        if fetch and not target.exists():
            repo, path = relative.split("/", 1)
            target.parent.mkdir(exist_ok=True, parents=True)
            with tempfile.TemporaryDirectory(dir=target.parent) as staging:
                tmp = Path(staging) / "download"
                with fetch(ARCHIVES[repo] + path) as src, tmp.open("xb") as output:
                    transfer(src, record, output)
                tmp.rename(target)
        else:
            with target.open("rb") as src:
                transfer(src, record)


def downloader(opener, snapshot):
    if snapshot and not re.fullmatch(r"\d{8}T\d{6}Z", snapshot):
        raise ValueError("Invalid Ubuntu snapshot timestamp")

    def fetch(url):
        try:
            return opener.open(url, timeout=90)
        except urllib.error.HTTPError as error:
            if (
                error.code != 404
                or not snapshot
                or not url.startswith(ARCHIVES["ubuntu"])
            ):
                raise
            error.close()
        path = url.removeprefix(ARCHIVES["ubuntu"])
        return opener.open(
            f"https://snapshot.ubuntu.com/ubuntu/{snapshot}/{path}", timeout=90
        )

    return fetch


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("plan", "fetch", "verify"))
    parser.add_argument("--notices", type=Path, required=True)
    parser.add_argument("--keyrings", type=Path, required=True)
    parser.add_argument("--mirror", type=Path, required=True)
    parser.add_argument(
        "--snapshot",
        help="Ubuntu snapshot timestamp for missing live files, e.g. 20261120T000000Z",
    )
    args = parser.parse_args()
    evidence = json.loads(
        (
            Path(__file__).resolve().parents[2] / "docs/image-notice-evidence.json"
        ).read_bytes()
    )
    data = args.notices.read_bytes()
    index = notice_index(data)
    coverage = index.get("notice_coverage")
    if coverage is None:
        # Historical amd64 archives recorded only the fixed evidence totals.
        expected_packages = evidence["installed_packages"]
    else:
        expected_packages = coverage["installed_packages"]
        if expected_packages != (
            coverage["conventional_copyright_files"] + coverage["supplemented_packages"]
        ):
            raise ValueError("Inconsistent image notice coverage")
    if len(index["packages"]) != expected_packages:
        raise ValueError("Unexpected number of installed packages")
    report = plan(index, indexes(args.mirror / "indexes", args.keyrings, evidence))
    report["notices_sha256"] = sha(data)
    manifest = args.mirror / "sources.json"
    content = json.dumps(report, indent=2, sort_keys=True) + "\n"
    print(
        f"{len(report['packages'])} binaries, {len(report['files'])} source files, {sum(f['bytes'] for f in report['files'].values())} bytes, {len(report['missing'])} missing source versions"
    )
    if args.action == "plan":
        with manifest.open("x") as output:
            output.write(content)
        if report["missing"]:
            raise SystemExit(f"Missing source versions: {report['missing']}")
        return
    if manifest.read_text() != content:
        raise ValueError("Source plan no longer matches notices and signed indexes")
    opener = urllib.request.build_opener(NoRedirect)
    check(
        report,
        args.mirror,
        downloader(opener, args.snapshot) if args.action == "fetch" else None,
    )
    print("All indexed dpkg source bytes match. Distribution review remains separate.")


if __name__ == "__main__":
    main()
